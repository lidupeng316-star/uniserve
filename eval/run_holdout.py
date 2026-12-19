"""独立留出集：新问法、未参与规则校准，只报分不调参（审计建议）。
运行：.venv/bin/python -m eval.run_holdout"""
import json, os, tempfile
os.environ["UNISERVE_DATABASE_URL"] = (
    f"sqlite:///{tempfile.mkdtemp(prefix='uniserve-holdout-')}/h.db")
os.environ.setdefault("UNISERVE_PUBLIC_DEMO_ENABLED", "1")
from pathlib import Path
from app.db import Base, SessionLocal, engine, ensure_schema
from app.seed import seed_if_empty, seed_stage2_if_needed
from app.knowledge_seed import seed_knowledge_if_empty
from app.catalog_seed import seed_catalog_v2_if_needed
from app.services import agent

Base.metadata.create_all(engine); ensure_schema()
db = SessionLocal()
seed_if_empty(db); seed_stage2_if_needed(db)
seed_knowledge_if_empty(db); seed_catalog_v2_if_needed(db)

cases = [json.loads(l) for l in
         (Path(__file__).parent / "holdout_cases.jsonl").read_text().splitlines() if l.strip()]
passed = 0
for i, c in enumerate(cases):
    r = agent.handle_message(db, 1, f"holdout-{i}", c["q"], actor="eval")
    human_ok = r["needs_human"] == c["human"]
    kw_ok = all(k in r["answer"] for k in c["kw"])
    ok = human_ok and kw_ok
    passed += ok
    print(("PASS" if ok else "FAIL"), c["q"], "|", r["state"],
          "|", r["answer"][:70].replace("\n", " "))
print(f"\n留出集 {passed}/{len(cases)} = {passed/len(cases):.1%}")
