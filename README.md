# VISION

Virtual Intelligent Software Innovation & Orchestration Network

VISION coordinates software delivery through a manager, specialist services, workflow graphs and approval gates. Its service stack uses Python, LangGraph, PostgreSQL and NATS. The integrated platform API starts from services.integration.main.

## Try the delivery workflow

Follow the [manager delivery guide](docs/MANAGER_DELIVERY.md) to turn a brief into a working tracker, review the blueprint, test the generated repository and publish it to a loopback staging server. The record management profile supports optional distributed inference over NATS. See the delivery guide for private worker setup. It uses Ollama through the existing model adapter.

## Development

Use Python 3.11 and Git in a fresh virtual environment.

```sh
pip install -r requirements-dev.txt
python -m pytest tests/ -q
python benchmarks/runner.py
```

The [CI workflow](.github/workflows/ci.yml) covers the test suite, benchmark, validation, docs and packaging. The [delivery workflow](.github/workflows/delivery.yml) runs local inference and exercises the resulting application in Chrome. It publishes the generated files and timing evidence for each successful run.

Keep database URLs, signing keys and provider credentials outside the repository. Use isolated test infrastructure for experiments. The delivery proof targets private staging only.
