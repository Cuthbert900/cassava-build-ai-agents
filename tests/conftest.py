import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)
DB = ROOT / "data" / "test_moderation.db"
for suffix in ("", "-wal", "-shm"):
    Path(str(DB) + suffix).unlink(missing_ok=True)

os.environ.update({
    "LLM_BACKEND": "mock",
    "MODERATION_API_KEYS": "platform-key",
    "MODERATOR_API_KEYS": "mod-key",
    "DB_PATH": str(DB),
    "AUTO_BLOCK": "off",
    "GROUP_POLICIES_DIR": str(ROOT / "policy" / "groups"),
    # Pin everything a local .env might set differently.
    "CRITICAL_CATEGORIES": "violence",
    "CRITICAL_RULE_IDS": "VI-THREAT,VI-SH,SX-MINOR,SX-NCII,SC-PHISH,OT-MAL,RULE-CSAM-001,RULE-SP-002,RULE-MC-001,RULE-MC-002,RULE-SH-001,RULE-VT-001,RULE-EXT-001",
    "URGENT_CATEGORIES": "hate,sexual_content,harassment,scam,impersonation,misinformation,other",
    "REVIEW_THRESHOLD": "0.5",
    "BLOCK_THRESHOLD": "0.85",
    "HIGH_PRIORITY_THRESHOLD": "0.85",
    "ON_LLM_FAILURE": "review",
    "WEBHOOK_URL": "",
    "WEBHOOK_SECRET": "",
    "APPEAL_WINDOW_DAYS": "30",
    "STRIKE_ACTIVE_DAYS": "90",
    "RATE_LIMIT_RPM": "1000",
})
