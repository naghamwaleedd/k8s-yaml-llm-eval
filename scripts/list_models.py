#!/usr/bin/env python3
"""List text models and inference profiles your account can call in this Region.
Copy the IDs you want into config/experiment.yaml (models: ... model_id)."""
import os

import boto3

region = os.environ.get("AWS_REGION", "eu-north-1")
b = boto3.client("bedrock", region_name=region)
print(f"Region: {region}\n\nFoundation models (text output, on-demand):")
for m in b.list_foundation_models(byOutputModality="TEXT")["modelSummaries"]:
    if "ON_DEMAND" in m.get("inferenceTypesSupported", []):
        print(f"  {m['modelId']:60s} {m['providerName']}")
print("\nInference profiles (use these IDs when a model is not on-demand in the Region):")
for p in b.list_inference_profiles()["inferenceProfileSummaries"]:
    print(f"  {p['inferenceProfileId']:60s} {p['inferenceProfileName']}")
