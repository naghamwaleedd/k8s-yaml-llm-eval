#!/usr/bin/env bash
# Stop paying for everything except the S3 data (the bucket has DeletionPolicy: Retain on purpose).
# Usage: ./scripts/teardown.sh [--delete-bucket]
set -euo pipefail
REGION="${AWS_REGION:-eu-north-1}"
STACK="${STACK_NAME:-k8s-llm-eval}"
BUCKET=$(aws cloudformation describe-stacks --region "$REGION" --stack-name "$STACK" \
  --query "Stacks[0].Outputs[?OutputKey=='BucketName'].OutputValue" --output text)
aws cloudformation delete-stack --region "$REGION" --stack-name "$STACK"
aws cloudformation wait stack-delete-complete --region "$REGION" --stack-name "$STACK"
echo "stack deleted; bucket $BUCKET kept (results are evidence for the report)"
if [[ "${1:-}" == "--delete-bucket" ]]; then
  aws s3 rb "s3://$BUCKET" --force --region "$REGION"
fi
