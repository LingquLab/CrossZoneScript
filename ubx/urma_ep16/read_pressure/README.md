# EP16 read-pressure validation

`run79.py` builds a pinned candidate, checks and releases authorized NPU/NIC holders, and runs one BS512 batch with quiet disabled. It saves controller logs and exports the last trace to the green result directory. `build79.py` is a separate compile-only entry.

Bridge entries can share the session working directory. Resolve the script resource directory before changing cwd, then create a unique task/iteration child before creating stage arguments or logs. A session-root `stage-args.json` can belong to unrelated work and must not serve as this task's execution marker. Never delete it to force a retry.

After a failed execution, read its exact saved result first. A failure at the pre-stage marker check means the stage subprocess was not launched; a new isolated execution may then proceed. Failures after staging or worker launch require evidence of the specific completed and active effects before retrying.
