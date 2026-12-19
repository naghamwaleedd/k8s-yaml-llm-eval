#!/usr/bin/env bash
# Deploy the stack, then upload the application code and dataset archive to S3.
# Usage: AWS_REGION=eu-north-1 ./scripts/deploy.sh /path/to/data.zip [alarm-email]
# Credentials: use your own IAM user (aws configure / SSO). Nothing is stored in this repository.
set -euo pipefail
cd "$(dirname "$0")/.."
REGION="${AWS_REGION:-eu-north-1}"
STACK="${STACK_NAME:-k8s-llm-eval}"
ZIP="${1:?path to CloudEval-YAML data.zip required}"
EMAIL="${2:-}"

PARAMS=()
[[ -n "$EMAIL" ]] && PARAMS+=("AlarmEmail=$EMAIL")
[[ -n "${KEY_NAME:-}" ]] && PARAMS+=("KeyName=$KEY_NAME")
[[ -n "${ALLOWED_HTTP_CIDR:-}" ]] && PARAMS+=("AllowedHttpCidr=$ALLOWED_HTTP_CIDR")
# Free-plan accounts only allow free-tier instance types; override sizes with env vars, e.g.
#   RUNNER_TYPE=m7i-flex.large WEB_TYPE=t3.small RUNNER_VOLUME_GIB=30 ./scripts/deploy.sh ...
[[ -n "${RUNNER_TYPE:-}" ]] && PARAMS+=("RunnerInstanceType=$RUNNER_TYPE")
[[ -n "${WEB_TYPE:-}" ]] && PARAMS+=("WebInstanceType=$WEB_TYPE")
[[ -n "${RUNNER_VOLUME_GIB:-}" ]] && PARAMS+=("RunnerVolumeGiB=$RUNNER_VOLUME_GIB")

echo ">> deploying CloudFormation stack $STACK in $REGION"
aws cloudformation deploy --region "$REGION" --stack-name "$STACK" \
  --template-file cloudformation/stack.yaml --capabilities CAPABILITY_IAM \
  ${PARAMS[@]:+--parameter-overrides "${PARAMS[@]}"}

BUCKET=$(aws cloudformation describe-stacks --region "$REGION" --stack-name "$STACK" \
  --query "Stacks[0].Outputs[?OutputKey=='BucketName'].OutputValue" --output text)
echo ">> bucket: $BUCKET"

echo ">> uploading code (instances poll for this file during boot)"
tar czf /tmp/app.tgz src config requirements.txt
aws s3 cp /tmp/app.tgz "s3://$BUCKET/code/app.tgz" --region "$REGION"

echo ">> uploading raw dataset archive (private bucket, never commit it to git)"
aws s3 cp "$ZIP" "s3://$BUCKET/raw/$(basename "$ZIP")" --region "$REGION"

aws cloudformation describe-stacks --region "$REGION" --stack-name "$STACK" \
  --query "Stacks[0].Outputs" --output table
echo "Next: aws ssm start-session --target <RunnerInstanceId>   (see README step 3)"
