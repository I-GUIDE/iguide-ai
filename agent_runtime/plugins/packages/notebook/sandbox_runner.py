"""Runs a Jupyter notebook's code cells IN THE SANDBOX (architecture stage 192).

This file is never imported by the agent. The notebook plugin copies its text into the
conversation's workspace (``.notebook/runner.py``) and runs it there with ``execute_code``'s
entrypoint, so it runs where any other code the agent writes runs: in the per-run container, with
no network, a read-only root and the conversation's packages.

It needs only the standard library, because the sandbox image has no Jupyter kernel. The cells
run in order in one namespace, the way "Run all" runs them in a fresh kernel:

- the value of a cell's last expression is its ``execute_result``;
- ``display(obj)`` adds a ``display_data`` output;
- open matplotlib figures become ``image/png`` outputs when the cell ends;
- the first error stops the run, and its traceback names the cell's own lines.

Lines starting with ``%`` or ``!`` (IPython magics and shell commands) are not Python and do not
run. They are reported, so the model can move a ``!pip install`` into the run's dependencies.

The notebook is written back after every cell, so a run cut off by its time limit still leaves the
outputs of the cells that finished. Each executed cell carries ``metadata.iguide_run`` with the
run's id, which the host reads to tell this run's cells from older outputs and then removes.
"""
import ast
import base64
import contextlib
import io
import json
import linecache
import sys
import traceback

JOB = ".notebook/job.json"
TEXT_LIMIT = 100_000          # characters of one stream kept in the notebook


def _source(cell):
    src = cell.get("source", "")
    return "".join(src) if isinstance(src, list) else str(src or "")


def _lines(text):
    return text.splitlines(True)


def _repr_data(obj):
    data = {"text/plain": _lines(repr(obj))}
    for method, mime in (("_repr_html_", "text/html"), ("_repr_markdown_", "text/markdown")):
        fn = getattr(obj, method, None)
        if callable(fn):
            try:
                got = fn()
            except Exception:  # noqa: BLE001 - a broken repr is not the cell's error
                got = None
            if isinstance(got, str) and got:
                data[mime] = _lines(got)
    png = getattr(obj, "_repr_png_", None)
    if callable(png):
        try:
            raw = png()
            if isinstance(raw, bytes):
                data["image/png"] = base64.b64encode(raw).decode("ascii")
        except Exception:  # noqa: BLE001
            pass
    return data


def _figures():
    plt = sys.modules.get("matplotlib.pyplot")
    if plt is None:
        return []
    out = []
    for num in list(plt.get_fignums()):
        buf = io.BytesIO()
        try:
            plt.figure(num).savefig(buf, format="png", bbox_inches="tight")
            out.append({"output_type": "display_data", "metadata": {},
                        "data": {"image/png": base64.b64encode(buf.getvalue()).decode("ascii"),
                                 "text/plain": ["<Figure>"]}})
        except Exception:  # noqa: BLE001
            continue
    plt.close("all")
    return out


def _stream(name, text):
    if len(text) > TEXT_LIMIT:
        text = text[:TEXT_LIMIT] + f"\n[... {len(text) - TEXT_LIMIT} more characters not kept]\n"
    return {"output_type": "stream", "name": name, "text": _lines(text)}


def main():
    with open(JOB, encoding="utf-8") as fh:
        job = json.load(fh)
    path, upto, run_id = job["path"], job.get("upto"), job["run_id"]
    with open(path, encoding="utf-8") as fh:
        nb = json.load(fh)
    try:
        import matplotlib
        matplotlib.use("Agg")
    except Exception:  # noqa: BLE001 - no matplotlib, no figures
        pass

    current = []

    def display(*objs, **_kw):
        for obj in objs:
            current.append({"output_type": "display_data", "metadata": {}, "data": _repr_data(obj)})

    namespace = {"__name__": "__main__", "display": display}
    count = 0
    for index, cell in enumerate(nb.get("cells", [])):
        if upto is not None and index > upto:
            break
        if cell.get("cell_type") != "code":
            continue
        count += 1
        kept, skipped = [], []
        for line in _source(cell).split("\n"):
            if line.lstrip().startswith(("%", "!")):
                skipped.append(line.strip())
                kept.append("")          # keep line numbers
            else:
                kept.append(line)
        code = "\n".join(kept)
        filename = f"<cell {index}>"
        linecache.cache[filename] = (len(code), None, _lines(code), filename)
        current = []
        out, err = io.StringIO(), io.StringIO()
        error = None
        result = None
        try:
            tree = ast.parse(code, filename=filename)
            last = None
            if tree.body and isinstance(tree.body[-1], ast.Expr):
                last = ast.Expression(tree.body.pop().value)
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                exec(compile(tree, filename, "exec"), namespace)
                if last is not None:
                    result = eval(compile(last, filename, "eval"), namespace)
        except BaseException as exc:  # noqa: BLE001 - SystemExit in a cell is that cell's error
            frames = traceback.extract_tb(exc.__traceback__)
            mine = [f for f in frames if f.filename.startswith("<cell ")] or frames[-1:]
            lines = traceback.format_list(mine) if mine else []
            if isinstance(exc, SyntaxError) and exc.lineno:
                lines = [f'  File "{filename}", line {exc.lineno}\n    {(exc.text or "").strip()}\n']
            error = {"output_type": "error", "ename": type(exc).__name__, "evalue": str(exc),
                     "traceback": ["Traceback (most recent call last):\n", *lines,
                                   f"{type(exc).__name__}: {exc}"]}
        outputs = []
        if out.getvalue():
            outputs.append(_stream("stdout", out.getvalue()))
        if err.getvalue():
            outputs.append(_stream("stderr", err.getvalue()))
        outputs.extend(current)
        outputs.extend(_figures())
        if error is None and result is not None:
            outputs.append({"output_type": "execute_result", "execution_count": count,
                            "metadata": {}, "data": _repr_data(result)})
        if error is not None:
            outputs.append(error)
        cell["outputs"] = outputs
        cell["execution_count"] = count
        meta = cell.setdefault("metadata", {})
        meta["iguide_run"] = {"id": run_id, "skipped_lines": skipped}
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(nb, fh, indent=1, ensure_ascii=False)
            fh.write("\n")
        if error is not None:
            break


if __name__ == "__main__":
    main()
