# Benchmark methodology

## Reproduce

Use a disposable host, record versions and hardware, then run `make speed-test` from the checkout. See the [historical samples](https://github.com/yaroslavlky/erivo/tree/main/speed-test). There is no direct Sentry throughput measurement yet.

## Compare

Match sampling, retention and payloads. Repeat each workload at fixed concurrency. Report whole-stack memory, latency percentiles, accepted and processed counts, queue drain time and time to visible issue separately.
