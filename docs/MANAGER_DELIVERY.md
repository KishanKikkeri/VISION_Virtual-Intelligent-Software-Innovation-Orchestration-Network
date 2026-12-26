# VISION manager delivery

This Linux profile turns a brief into a browser-based record management app with categories, persistent local items, completion and removal. The existing manager nodes handle phase transitions. Ollama supplies a validated blueprint. The renderer accepts data only and generates HTML, a smoke test, documentation and a Git repository. No model-generated shell or Python is executed. The optional NATS worker separates inference from the manager. Blueprints support text, number, date and email fields, search and numeric totals for uses such as stock lists, event schedules and task tracking.

## Run

Use Python 3.11, Git, requirements-dev.txt, an Ollama server and a private directory writable only by the trusted manager process. Supply the same DATABASE_URL and JWT_SECRET as the identity service. Set OLLAMA_BASE_URL to the inference host and OLLAMA_MODEL to an installed tag. For Qwen3-Coder-30B-A3B run ollama pull qwen3-coder:30b on a sufficiently provisioned machine. The worker also recognizes the 30b alias when the configured 30b-a3b tag is absent. It refuses to silently use a smaller model.

Use a short-lived VISION access token in VISION_ACCESS_TOKEN. Keep the signing secret on the worker. Do not grant users shell or filesystem access to the worker. This offline verifier checks signature, expiry, subject, token type and role. It does not query live session revocation. Use a dedicated workspace for each project.

```sh
export RUN="$HOME/.vision/issue-demo"
python -m services.manager.delivery "$RUN" start --brief 'Build a bug tracker for frontend and backend issues'
```

The author can be a developer, admin or owner. Inspect run.json. For each gate have a distinct admin or owner authorize the worker with their access token. Supply the current approval digest after review. The requirements approval triggers inference, architecture approval builds the repository, and deployment approval stages it. Each digest is valid for one specific gate of that run. The reviewer can use reject instead of approve.

```sh
python -m services.manager.delivery "$RUN" approve --digest "$REVIEWED_DIGEST"
python -m services.manager.delivery "$RUN" serve --port 8099
```

Open http://127.0.0.1:8099. Only verified HTML is served. The generated repository lives at RUN/revision with the actual revision taken from run.json. A browser's storage belongs to that origin. Use separate origins for separate users.

## Recovery and measurement

Use resume with an administrator token after interruption. The lock excludes simultaneous writers. An interrupted inference may repeat. A failed promotion restores the last stage pointer. After two successful deployments in the same workspace, rollback restores the previous release. Do not edit the worker state manually. Back up the entire directory including revision folders. No external cloud environment is changed.

Run pytest tests/delivery -q for failure drills. The Manager delivery workflow uses disposable identities and a smaller CPU model by default. Its proof.json records phase events, model name, token usage, inference and browser timings. The browser check adds an item, reloads, completes and removes it. The proof is a functional benchmark for one workload. The larger model requires a suitable runner. For a local proof install playwright and Chrome and run PYTHONPATH=. python scripts/ops/prove_delivery.py /tmp/new-vision-proof with a fresh output path and OLLAMA_MODEL set.

### Separate inference workers

Set VISION_DESIGN_NATS on the manager and design workers to the same private NATS broker. Start workers with python -m services.manager.design_worker and set OLLAMA_MODEL and OLLAMA_BASE_URL on each worker. Use a dedicated TLS broker with authenticated identities, subject ACLs and protected reply inboxes outside loopback. Briefs are sent to the broker. Keep signing credentials, approval tokens and repository access off workers. Only the manager validates approvals, builds and publishes. If the broker or model is unavailable, restore the worker and run resume. No fallback to an unapproved model occurs.

The delivery CI uses a disposable loopback broker, submits a design with no worker, checks the saved checkpoint, starts a separate worker without manager credentials and resumes the approved run before staging.

### Memory-mapped 30B proof

The Qwen3 Coder 30B delivery workflow downloads the official Ollama model, serves its GGUF layer with llama.cpp on loopback, then runs an inventory brief through manager approvals, generated unit tests and staging verification. This CPU path uses disk-backed memory mapping. It downloads approximately 19 GB, so it only runs on changes to that proof or manual dispatch. The transport is OpenAI-compatible and no cloud API key is used. Approval identities are disposable CI fixtures.
