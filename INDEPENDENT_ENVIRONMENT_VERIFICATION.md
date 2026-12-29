# Reproducing technical checks for 0.9.3

Follow README.md for Docker or INSTALLATION.md for Python 3.12. Check the ZIP against its adjacent SHA-256 file before extracting. The manifest lists every file except itself.

From the extracted studio directory in a fresh Python 3.12 virtual environment, run

~~~
python -m pip install -c docs/verified-constraints.txt ".[dev]"
python -m pip check
python -m ruff check .
python -m pytest -ra
~~~

Check the final counts for failures and skips. Browser checks run separately. Use temporary data for workflow testing. Confirm readiness after restarting. See the accompanying release audit for results.
