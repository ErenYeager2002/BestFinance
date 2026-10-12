"""Configure an independent core before importing any financial modules."""
import os
import sys
from pathlib import Path

SERVICE_ROOT = Path(__file__).resolve().parents[2]
CORE_ROOT = Path(os.environ.get("BESTFINANCE_AR_CORE_ROOT", SERVICE_ROOT / "vendor/financial-core")).resolve()
if not (CORE_ROOT / "backend/app/main.py").is_file():
    raise RuntimeError("BestFinance 核销执行包缺失。")
sys.path.insert(0, str(CORE_ROOT / "backend"))
os.environ.setdefault("FINANCIAL_PROJECT_ROOT", str(CORE_ROOT))
os.environ.setdefault("FINANCIAL_SKILL_DIR", str(CORE_ROOT / "skills"))
os.environ.setdefault("FINANCIAL_EXTERNAL_SKILL_DIR", "")
data = Path(os.environ.get("BESTFINANCE_AR_DATA_DIR", "/opt/bestfinance-ar-fast/data")).resolve()
os.environ.setdefault("FINANCIAL_DATA_DIR", str(data))
os.environ.setdefault("FINANCIAL_DATABASE_URL", f"sqlite:///{data / 'finance.db'}")
os.environ.setdefault("FINANCIAL_ENV", "development")
os.environ.setdefault("FINANCIAL_TRUSTED_ORIGINS", "http://127.0.0.1:8000,http://localhost:8000")
os.environ.setdefault("FINANCIAL_NETWORK_POLICY_MODE", "internal")
os.environ.setdefault("FINANCIAL_ZHIYUN_BASE_URL", "http://192.168.10.167:18880")
