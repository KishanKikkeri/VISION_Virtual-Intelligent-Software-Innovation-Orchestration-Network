# M6+ Engineering Roadmap (Post-M5.2)

This roadmap covers longer-term engineering objectives beyond the M5.1/M5.2 release.

## Tracks

| Track | Area | Key Deliverables |
| ----- | ---- | ---------------- |
| M6.1 | Multi-user collaboration & project sharing | `ProjectMember` model/store, per-project roles (`owner`, `editor`, `viewer`), member invite/revoke endpoints, project-scoped access checks |
| M6.2 | Granular agent & tool permission management | Per-agent/per-tool capability allowlists, path-prefix & network-domain scoping, policy evaluation helpers |
| M6.3 | Container / OS-level plugin isolation | `ContainerSandboxRunner` (`docker run --rm --network=none --read-only` with memory/CPU flags and graceful availability checks) |
| M6.4 | Workflow visualization & execution monitoring | Live LangGraph checkpointer (`PostgresSaver`) integration with `replay_engine` and `workflow_designer` |
| M6.5 | Agent observability & cost/token accounting | Per-project/agent/model cost & latency attribution across `TokenLedger` and `dashboard_service` |
| M6.6 | Extended fault-tolerance & recovery testing | Automated Postgres/NATS/Qdrant restart, DLQ replay, and checkpoint resume chaos drills |
| M6.7 | Plugin ecosystem & developer docs | Plugin scaffolding CLI, strict bundle validation, and developer SDK guides |
| M6.8 | Performance benchmarking & scalability | Concurrency/throughput baselines and CI regression thresholds |
| M6.9 | Operational automation | Automated backup/restore verification, zero-downtime migration checks, and Helm/Compose smoke tests |

