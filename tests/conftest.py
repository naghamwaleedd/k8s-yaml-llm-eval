import os
import sys
from pathlib import Path

os.environ.setdefault("AWS_EC2_METADATA_DISABLED", "true")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
os.environ.setdefault("K8SLLM_BUCKET", "test-bucket")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
