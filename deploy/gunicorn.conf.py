"""What the agent's server does once a worker has loaded it (the image's CMD, stage 346).

The gateway's front runs the same image and loads the same application, with a command of its own that
does not name this file."""


def post_worker_init(worker):
    from agent_runtime import admin_run

    admin_run.take_up_cut_runs()
