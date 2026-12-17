"""The Standupless staging seed: a power-user workspace sized from our own, for scale and perf runs.

Nothing here ships in the Lambda image, which copies `app/` only, and every write is refused
outside a local, test or staging environment.
"""
