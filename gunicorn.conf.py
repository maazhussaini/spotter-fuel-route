"""Production server settings: `gunicorn config.wsgi` picks this file up automatically.

Requests spend most of their time waiting on the routing API, so each worker runs
threads (gthread) rather than one blocking request at a time. `preload_app` loads the
station and place tables once in the master, so forked workers share those pages.
"""

import multiprocessing
import os

bind = os.environ.get("BIND", "0.0.0.0:8000")
workers = int(os.environ.get("WEB_CONCURRENCY", min(4, multiprocessing.cpu_count())))
worker_class = "gthread"
threads = int(os.environ.get("GUNICORN_THREADS", 8))
preload_app = True
timeout = 45            # > connect + read timeouts, retries and the per-route lock wait
graceful_timeout = 20
keepalive = 5
max_requests = 2000     # recycle workers now and then to cap memory growth
max_requests_jitter = 200
accesslog = "-"
