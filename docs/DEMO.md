# Live demo script (about 5 minutes, runs on AWS)

Do the setup before the discussion. Everything below must run against your deployed stack, not a local copy.

## Before you go in (30 minutes ahead)

1. Start the runner and confirm the web instances are healthy (EC2 console, Target groups, all targets healthy).
2. Open these tabs: CloudFormation stack Resources, VPC resource map, EC2 instances, Auto Scaling group Activity, CloudWatch dashboard, S3 bucket results/ prefix.
3. Open `docs/architecture.drawio` in draw.io for zooming during the talk.
4. Put the ALB DNS name in a shell variable: `ALB=http://<alb-dns-name>`
5. Open a Session Manager shell to the runner (EC2 console, Connect, Session Manager).
6. Have the load-test screenshot and the final `results/report/summary.csv` ready as a fallback.

## Step 1: Console tour (1 min)

- CloudFormation: show that one stack created everything (this is bonus C3).
- VPC resource map: two Availability Zones, public and private subnets, internet gateway, NAT gateway.
- Say which security group allows what: ALB from the internet, web only from the ALB, runner no inbound.

## Step 2: Experiment on the runner (2 min)

In the Session Manager shell:

```bash
cd /opt/k8sllm && export PYTHONPATH=/opt/k8sllm/src && source venv/bin/activate
python -m k8sllm.runner run --models <model-key> --configs baseline,rag_loop --limit 3 --force
python -m k8sllm.runner report
aws s3 ls s3://$BUCKET/results/ --recursive | tail
```

Show that a result file lands in S3 and that the Lambda summary appears (CloudWatch log group of the Lambda, or the summary object).

Fallback if Bedrock throttles: show the existing `results/report/summary.csv` and say so.

## Step 3: Call the load-balanced service (1 min)

```bash
curl -s $ALB/health
curl -s -X POST $ALB/validate -H 'content-type: application/json' \
  -d '{"yaml":"apiVersion: v1\nkind: Pod\nmetadata:\n  name: demo\nspec:\n  containers:\n  - name: c\n    image: nginx\n"}'
```

Repeat `/health` a few times and point out the instance id changes between calls (traffic spread across both zones).

## Step 4: Scaling under load (1 min)

Start the load test a few minutes before this step so scaling is already visible:

```bash
python scripts/load_test.py $ALB --concurrency 64 --seconds 600
```

Show the Auto Scaling group Activity tab (new instances launching), the CloudWatch dashboard (CPU and request count rising) and the alarm state.

## Questions to be ready for

- Why these subnets and why a NAT gateway? Private instances need outbound access (Bedrock, package mirrors) without being reachable from the internet.
- Why not give the instances access keys? Instance-profile roles give short-lived credentials and nothing to leak.
- What does it cost per run? Read it from the Billing console and from the report's token counts; do not quote a number you cannot show.
- What happens if one Availability Zone fails? The ASG and ALB keep serving from the other; the runner is a single instance and would need a restart (state a limitation honestly).
- Where could the result be wrong? Environment-dependent unit tests (image pulls), small test set, one run per configuration.

## After the demo

Stop the runner instance and scale the ASG down, or run `scripts/teardown.sh`, to stop charges.
