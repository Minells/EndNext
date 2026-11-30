"""Launch the local application or its isolated worker."""

import sys

if len(sys.argv) > 1 and sys.argv[1] == "--worker":
    from .worker import main as run_worker

    raise SystemExit(run_worker(sys.argv[2:]))

if __name__ == "__main__":
    from .server import main

    raise SystemExit(main())
