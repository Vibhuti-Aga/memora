"""Use the Memora profile locally and instance credentials on the deployment host."""
import os

import boto3
from botocore.config import Config


def client(service):
    profile = None if os.getenv("MEMORA_INSTANCE_ROLE") == "1" else "memora"
    return boto3.Session(profile_name=profile, region_name="ap-south-1").client(
        service, config=Config(connect_timeout=5, read_timeout=30, retries={"total_max_attempts": 3})
    )
