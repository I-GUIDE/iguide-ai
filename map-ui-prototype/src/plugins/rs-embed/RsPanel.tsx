// The satellite-embedding operations panel: the widget the rs_embed backend plugin names in its
// manifest (`widget: "rs-embed-operations"`). It was part of ChatPanel; it is a frontend plugin
// now, and it needs the map, because every operation starts from a region drawn on it
// (architecture stage 134).
import { useEffect } from 'react';
import { useShell } from '../../shell/ShellContext';
import type { ComposerApi } from '../../shell/plugin';
import { createStore, useStore } from '../../shell/store';
import { useMap } from '../map/store';

// The satellite-embedding models the service actually offers, grouped the way the choice
// matters: a precomputed model answers in seconds, an on-the-fly one runs the encoder. Six of
// the twenty, chosen to be worth demonstrating rather than exhaustive — "Which satellite
// embedding models can I use?" asks the agent for the full list, live.
const RS_MODELS: { group: string; ids: string[] }[] = [
  { group: 'Precomputed — answers in seconds', ids: ['gse', 'copernicus', 'tessera'] },
  { group: 'On the fly — runs the encoder', ids: ['clay', 'prithvi', 'terramind'] },
];

const RS_YEARS = ['2024', '2023', '2022', '2021', '2020', '2019', '2018'];

// embed_region truncates to _MAX_MODELS_PER_CALL SILENTLY (rs_embed_tools._MAX_MODELS_PER_CALL), so a
// sixth pick would vanish without a word. Stop at the cap in the UI, where it can be explained.
const RS_MAX_MODELS = 5;
// The second group runs the encoder at request time. Every model in one embed_region call shares
// a SINGLE 600s budget (rs_embed_tools._TIMEOUT_S, 600s), so two of these together can blow it and lose the
// whole call — including the models that had already finished.
const RS_ONTHEFLY = ['clay', 'prithvi', 'terramind'];

// Written as the phrase that goes INTO the question, so the composed prompt reads like some-
// thing a person would type rather than a form serialised into a sentence. `over` is the same
// window across SEVERAL years, for the Change question.
const RS_SEASONS: { id: string; label: string; phrase: (y: string) => string; over: (ys: string) => string }[] = [
  { id: 'summer', label: 'Jun–Sep',    phrase: (y) => `June–September ${y}`,     over: (ys) => `June–September of ${ys}` },
  { id: 'spring', label: 'Mar–May',    phrase: (y) => `March–May ${y}`,          over: (ys) => `March–May of ${ys}` },
  { id: 'autumn', label: 'Sep–Nov',    phrase: (y) => `September–November ${y}`, over: (ys) => `September–November of ${ys}` },
  { id: 'year',   label: 'whole year', phrase: (y) => `the whole of ${y}`,       over: (ys) => `the whole of ${ys}` },
];

/** The years the Change question compares: `year` and two before it, two apart where there is
 *  room. Naively year-4/year-2 both clamp to the 2017 floor (GSE's first year), so 2018 and 2019
 *  each asked about "2017, 2017 and 2019" — and now that every year is put on the map, that is
 *  two identical layers, not just a clumsy sentence. Fill upward instead, and return however many
 *  distinct years actually exist: at 2018 there are only two. */
function rsChangeYears(year: string): string[] {
  const y = Number(year);
  const lo = 2017;
  const seen = new Set<number>();
  for (const v of [y - 4, y - 2, y]) seen.add(Math.max(lo, v));
  for (let v = lo; seen.size < 3 && v <= y; v++) seen.add(v);
  return [...seen].sort((a, b) => a - b).map(String);
}

/** "a", "a and b", "a, b and c" — the question has to read like English, not a serialised array. */
function listJoin(items: string[]): string {
  if (items.length < 2) return items[0] || '';
  return `${items.slice(0, -1).join(', ')} and ${items[items.length - 1]}`;
}

// The four operations, composed from the current model and period rather than frozen. The
// point of the demo is that these ARE parameters — a fixed "gse, June–September 2022" shows
// one cell of the space and hides that the rest exists.
function rsActions(models: string[], year: string, season: string) {
  const sn = RS_SEASONS.find((s) => s.id === season) || RS_SEASONS[0];
  const when = sn.phrase(year);
  const changeYears = rsChangeYears(year);
  // Only Embed takes several, and the reason is real rather than historical: embed_region sends
  // the whole list to /api/embed in ONE request and gets a layer back per model. The other three
  // are composed from ONE embedding — clustering it, differencing it across periods, running a
  // head on it — and each of those is defined against a single latent space, so a second model
  // would mean a second, separate analysis rather than a richer one. The rest read the first pick.
  // (There are no segment/change/predict tools to check against; see the composition contract in
  // embed_region's docstring.)
  const model = models[0] || 'gse';
  const many = models.length > 1;
  const modelList = listJoin(models);
  return [
    // Deliberately NOT "side by side" or "on a shared basis" for several models: that is the
    // documented trigger for align_embedding_colors, which REFUSES across models — each has its
    // own dimension and its own arbitrary frame (gse 64, tessera 128, terramind 384,
    // copernicus/prithvi 768), so a shared PCA basis is undefined, not merely unimplemented.
    // Each model gets its own layer and its own colours, and the sentence promises nothing more.
    { label: 'Embed',
      prompt: many
        // Every model renders the SAME footprint at opacity .85, so the layers stack and only the
        // top one shows — without being told, that reads as "only one model ran". Asking for the
        // list is what turns the stack into something navigable with the layer-list eye toggles.
        ? `Embed this drawn region with the ${modelList} models for ${when}, put each model's embedding on the map as its own layer, and list them — they cover the same ground, so only the top one is visible until I toggle the rest.`
        : `Embed this drawn region with the ${model} model for ${when} and put the embedding on the map.` },
    // Every operation below the first is COMPOSED from the embedding rather than naming a
    // one-shot tool, because those tools no longer exist: the agent embeds, then writes the
    // clustering / differencing / prediction against the package in code. The questions are
    // worded as outcomes, not as tool calls, so they keep working as the composition changes.
    { label: 'Segment',
      prompt: `Embed this drawn region with the ${model} model for ${when}, then cluster that embedding into 6 look-alike zones and put the zones on the map.` },
    // Composed rather than asking for a change tool, which returned a CSV and NO layer and threw
    // its per-year embeddings away — it told you THAT the place changed, not what changed.
    // Embedding each year instead puts them all on the map (start/end are part of the layer id,
    // so they do not collide), leaves reusable packages behind, and makes the change readable as
    // colour change. Here a shared basis IS meaningful: one model, one space, and
    // align_embedding_colors already numbers same-region repeats.
    { label: 'Change',
      prompt: `Embed this drawn region with the ${model} model for ${sn.over(listJoin(changeYears))}, put each year's embedding on the map on one shared colour basis, and work out from them how much the region changed year to year.` },
    { label: 'Predict',
      prompt: `Embed this drawn region with the ${model} model for ${when}, then run whatever pretrained heads cover ${model} on that embedding and report each prediction with its validation score. If no head covers ${model}, say so and tell me which models do.` },
  ];
}

// Starter questions for the remote-sensing tab. None of these needs a region drawn first — a
// starter that fails until you have done something else teaches the wrong thing about the tab.
const RS_SUGGESTIONS = [
  'Which satellite embedding models can I use?',
  'Embed Urbana, Illinois with the GSE model',
  'What can you do with satellite embeddings?',
  // Was "Compare Champaign and Urbana on a shared PCA basis" — the heaviest thing on the page
  // sitting where the lightest ought to be. It embedded two WHOLE cities (~30 km² each, tens of
  // thousands of tiles) before it could align anything, so the one starter a visitor is most
  // likely to click ran for minutes and spent imagery quota on the deployment's credential.
  // A 1 km box each keeps the point of it — one shared basis is what makes two regions
  // comparable by colour at all — at roughly a thirtieth of the ground, and names GSE, which
  // is precomputed and returns in seconds rather than being computed on the fly.
  'Compare 1 km boxes in Champaign and Urbana with GSE on a shared colour basis',
];

// What is picked, kept outside the component: the panel is taken off the page when it is closed,
// and its picks were ChatPanel state that outlived that.
const rsStore = createStore<{ op: string | null; models: string[]; year: string; season: string; sentSeen: number }>(
  { op: null, models: ['gse'], year: '2022', season: 'summer', sentSeen: 0 });

export { RS_SUGGESTIONS };

export function RsPanel({ composer }: { composer: ComposerApi }) {
  const shell = useShell();
  const hasRegion = useMap((s) => !!s.drawnRegion);
  // Which operation is STAGED. Clicking one does not fire it: it writes the composed question
  // into the composer and opens the settings that built it, so the question can be read, tuned
  // and edited before it is asked. null means nothing is staged and the settings stay closed —
  // three selects above every conversation, for an operation nobody has chosen yet, is a form
  // where an offer belongs.
  const rsOp = useStore(rsStore, (s) => s.op);
  const setRsOp = (op: string | null) => rsStore.set((s) => ({ ...s, op }));
  // A LIST, because Embed takes several models in one call and returns a layer each. The other
  // three operations read the first entry — see rsActions.
  const rsModels = useStore(rsStore, (s) => s.models);
  const rsYear = useStore(rsStore, (s) => s.year);
  const rsSeason = useStore(rsStore, (s) => s.season);
  const setRsModels = (models: string[]) => rsStore.set((s) => ({ ...s, models }));
  const setRsYear = (year: string) => rsStore.set((s) => ({ ...s, year }));
  const setRsSeason = (season: string) => rsStore.set((s) => ({ ...s, season }));

  // Stage an operation, or re-stage the current one after a setting changes.
  const stageRs = (label: string | null, models = rsModels, year = rsYear, season = rsSeason) => {
    if (!label) return;
    // Switching to an operation that takes ONE model drops the extra picks instead of leaving
    // a selection lit that the composed question will not use.
    const use = label === 'Embed' ? models : models.slice(0, 1);
    const action = rsActions(use, year, season).find((a) => a.label === label);
    if (!action) return;
    if (use.length !== models.length) setRsModels(use);
    setRsOp(label);
    composer.stage(action.prompt);
  };

  // A setting changed: rewrite the staged question so the composer always shows what will
  // actually be sent. Only while something IS staged — otherwise changing a select would put
  // text into an empty composer the user never asked for.
  const setRsOption = (which: 'year' | 'season', value: string) => {
    const next = { year: rsYear, season: rsSeason, [which]: value } as
      { year: string; season: string };
    if (which === 'year') setRsYear(value);
    if (which === 'season') setRsSeason(value);
    stageRs(rsOp, rsModels, next.year, next.season);
  };

  // Only Embed composes a question about several models, so only Embed selects several. On any
  // other operation the chips behave as a radio group — the extra picks would be silently
  // dropped by a scalar-model tool, and a control that ignores what you told it is worse than
  // one that never offered.
  const rsMultiOk = rsOp === 'Embed';
  const toggleRsModel = (id: string) => {
    let next: string[];
    if (!rsMultiOk) next = [id];
    else if (rsModels.includes(id)) {
      // Never empty: a question needs a model, and the composer would read "with the  models".
      next = rsModels.length > 1 ? rsModels.filter((m) => m !== id) : rsModels;
    } else {
      if (rsModels.length >= RS_MAX_MODELS) return;   // the cap is enforced on the button too
      // Keep the declared order, so the sentence reads the same however they were clicked.
      const order = RS_MODELS.flatMap((g) => g.ids);
      next = order.filter((m) => m === id || rsModels.includes(m));
    }
    setRsModels(next);
    stageRs(rsOp, next, rsYear, rsSeason);
  };
  // The question has been asked, so nothing is staged any more — a later change to a select
  // must not rewrite a composer the user has moved on from.
  // Compared with the count last seen, not run on every mount: reopening the panel must not
  // forget a staged operation, and a message sent while it was closed still must.
  useEffect(() => {
    if (composer.sent === rsStore.get().sentSeen) return;
    rsStore.set((s) => ({ ...s, op: null, sentSeen: composer.sent }));
  }, [composer.sent]);

  if (shell.pref<boolean>('spatial', true) === false) return null;
  return (
    <div className="rspanel demo">
      <ol className="rssteps">
        <li className={hasRegion ? 'done' : ''}>
          {shell.mainOpen && shell.mainKey === 'map' ? 'Right-click or right-drag on the map to draw a region'
                        : 'Open the map, then right-click or right-drag to draw a region'}
        </li>
        <li className={hasRegion ? '' : 'muted'}>Pick an operation</li>
      </ol>
      <div className="rsrow">
        {rsActions(rsModels, rsYear, rsSeason).map((a) => (
          <button key={a.label} className={`rsbtn ${rsOp === a.label ? 'on' : ''}`}
            disabled={composer.busy || !hasRegion}
            aria-pressed={rsOp === a.label}
            title={hasRegion ? a.prompt : `Draw a region on the map first — then: ${a.prompt}`}
            onClick={() => stageRs(a.label)}>{a.label}</button>
        ))}
      </div>

      {/* The settings that BUILT the staged question, shown only once there is one. They
          sit below the operations and above the composer, between the choice they belong
          to and the text they rewrite. */}
      {rsOp && (
        <div className="rsopts">
          {/* Chips, not a <select>. The composer cannot be the readout of what is picked:
              .box textarea is a fixed 40px with no auto-grow, so at a 380px pane it shows
              about 22 characters and the model names sit well past that. The control has to
              carry the selection itself, and a popover would hide it again. Its own full
              width line, so adding models pushes nothing else around. */}
          <div className="rsmodels" role="group"
               aria-label={rsMultiOk ? `Models — up to ${RS_MAX_MODELS}` : 'Model'}>
            {/* No visible label: it costs ~45px, which is exactly what pushes the six chips
                from one line to three at the default 460px pane. The model ids are self-
                identifying beside "year" and "months", each chip's title names its group, and
                the group carries the accessible name. */}
            {RS_MODELS.flatMap((g) => g.ids).map((id) => {
              const on = rsModels.includes(id);
              const full = rsMultiOk && !on && rsModels.length >= RS_MAX_MODELS;
              const group = RS_MODELS.find((g) => g.ids.includes(id))?.group ?? '';
              return (
                <button key={id} type="button"
                  className={`rschip ${on ? 'on' : ''}`}
                  // A radio group when the operation takes one model, a checkbox set when it
                  // takes several — so the semantics match what clicking actually does.
                  role={rsMultiOk ? 'checkbox' : 'radio'} aria-checked={on}
                  disabled={full}
                  title={full
                    ? `The service takes at most ${RS_MAX_MODELS} models in one call`
                    : `${id} — ${group}`}
                  onClick={() => toggleRsModel(id)}>{id}</button>
              );
            })}
            {rsMultiOk && rsModels.filter((m) => RS_ONTHEFLY.includes(m)).length > 1 && (
              <span className="rswarn" role="status">
                two encoders share one 10-minute budget — if it runs out you lose the whole call
              </span>
            )}
          </div>
          <label>year
            <select value={rsYear} onChange={(e) => setRsOption('year', e.target.value)}>
              {RS_YEARS.map((y) => <option key={y} value={y}>{y}</option>)}
            </select>
          </label>
          <label>months
            <select value={rsSeason} onChange={(e) => setRsOption('season', e.target.value)}>
              {RS_SEASONS.map((sn) => <option key={sn.id} value={sn.id}>{sn.label}</option>)}
            </select>
          </label>
        </div>
      )}
    </div>
  );
}
