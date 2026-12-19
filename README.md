# Can an LLM write Kubernetes YAML that actually deploys?

This is our CS489 (Cloud Computing) Phase 2 project, Team 50. We take plain-English requests such as "a deployment
running nginx with 3 replicas", ask an Amazon Bedrock model to write the Kubernetes YAML, and then check the result by
applying it to a real cluster and running the problem's own unit test. We use the Kubernetes problems from
[CloudEval-YAML](https://github.com/alibaba/CloudEval-YAML) as the benchmark.

The question we wanted to answer: do two simple additions help a model get more of these right?

| Config | What it does |
|---|---|
| `baseline` | One zero-shot call with the original CloudEval-YAML prompt |
| `rag` | Adds the 3 most similar solved problems from the train split to the prompt |
| `loop` | Runs a YAML parser and a schema check (`kubeconform`) and sends the errors back, up to 3 times |
| `rag_loop` | Both of the above |

The repair loop only ever sees parser and schema errors. It never sees unit-test output, so it can't learn the answer
from the test.

## What we found

60 test problems, one run per cell, temperature 0. Numbers are the unit-test pass rate.

| Config | Nova Lite | Nova Pro |
|---|---|---|
| baseline | 0.45 | 0.52 |
| rag | 0.58 | 0.68 |
| loop | 0.48 | 0.60 |
| rag_loop | 0.62 | 0.73 |

Retrieval gave most of the improvement. The loop on its own helps less, mostly because it fixes schema mistakes and
not wrong behaviour. With Nova Pro, `rag_loop` fixed 14 problems that the baseline got wrong and broke 1 (exact sign
test, p = 0.001). With only 60 problems and a single run there are no error bars yet, so treat the Nova Lite loop
result in particular as inconclusive. The full tables are in the report and in `results/report/` in the S3 bucket.

## How it runs on AWS

![architecture](docs/architecture.png)

Everything is created by one CloudFormation stack (`cloudformation/stack.yaml`) in `eu-north-1`. The editable diagram
is `docs/architecture.drawio`; open it at draw.io.

- One VPC across two Availability Zones. Public subnets hold only the load balancer and the NAT gateway. The
  experiment runner and the web instances sit in private subnets.
- An EC2 runner does the heavy work: it calls Bedrock, validates the YAML and runs the unit tests on two `kind`
  clusters.
- A small web service (FastAPI) runs on an Auto Scaling group of 2 to 4 instances behind an Application Load Balancer.
  It scales on requests per target and on CPU.
- S3 holds the dataset and every result file. A Lambda function writes a summary whenever a result file arrives.
- CloudWatch has a dashboard, log groups and two alarms (CPU and unhealthy targets) that notify through SNS.
- There are no SSH ports and no access keys. We connect with Session Manager, and the instances use IAM roles.

## Repository layout

```
cloudformation/stack.yaml   the whole infrastructure
src/k8sllm/                 dataset prep, retrieval, generation, metrics, runner CLI, report, web service
scripts/                    deploy.sh, teardown.sh, create_iam_users.sh, list_models.py, load_test.py
config/experiment.yaml      every experiment setting (models, k, repair rounds, seeds, number of clusters)
lambda/                     the result-summary function
tests/                      offline unit tests
docs/                       architecture diagram, its generator and the demo script
```

S3 bucket layout (`k8s-llm-eval-<account>-<region>`, private, versioned, encrypted):

```
raw/         data.zip exactly as downloaded
processed/   problems.jsonl, split.json, dataset_summary.json, index/ (train-problem embeddings)
results/     calibration.json, runs/*.jsonl, summaries/, report/
code/        the code bundle the EC2 instances download at start-up
```

## Reproducing the results

You need an AWS account, the AWS CLI configured with your own IAM user, the Session Manager plugin, and Bedrock access
to the models listed in `config/experiment.yaml` (`python scripts/list_models.py` shows what your account can call).

Get `data.zip` from the CloudEval-YAML repository. Its password is in that repository's `benchmark.py`. Please don't
commit or publish the unzipped data; the benchmark authors ask people not to.

```bash
# 1. Deploy the stack and upload the code and the raw dataset (about 10 minutes)
AWS_REGION=eu-north-1 ./scripts/deploy.sh /path/to/data.zip you@example.com

# 2. Open a shell on the runner (no SSH)
aws ssm start-session --target <RunnerInstanceId from the stack outputs>
sudo -i && cd /opt/k8sllm
export CLOUDEVAL_ZIP_PASSWORD='<from upstream benchmark.py>'

# 3. Prepare the data
python -m k8sllm.runner prepare      # raw/ -> problems + stratified 70/30 split (seed 489)
python -m k8sllm.runner index        # embed the train problems for retrieval
python -m k8sllm.runner calibrate    # keep only test problems whose own reference passes its unit test

# 4. Try a few problems, then run the whole grid in the background
python -m k8sllm.runner run --limit 3 --models nova-lite --configs baseline loop
nohup python -m k8sllm.runner run >> /var/log/k8sllm/runner.log 2>&1 &
tail -f /var/log/k8sllm/runner.log

# 5. Build the tables and figures
python -m k8sllm.runner report
```

If you start the web service before running `index`, the instances won't have the retrieval index and `/generate`
returns 503 for `rag` and `rag_loop`. Run an instance refresh on the Auto Scaling group afterwards and they pick it up.

Instance sizes can be changed when you deploy, for example `RUNNER_TYPE=m5.2xlarge RUNNER_VOLUME_GIB=100 ./scripts/deploy.sh ...`,
and `evaluation.clusters` in the config controls how many `kind` clusters run tests in parallel. We used an
`m7i-flex.large` runner with 2 clusters.

## Trying the web service

```bash
ALB=$(aws cloudformation describe-stacks --stack-name k8s-llm-eval \
      --query "Stacks[0].Outputs[?OutputKey=='AlbDnsName'].OutputValue" --output text)

curl http://$ALB/health
curl -s -X POST http://$ALB/generate -H 'content-type: application/json' \
  -d '{"question":"Write a k8s YAML for a deployment running nginx:1.25 with 3 replicas, label app: web","config":"rag_loop"}'
```

`http://$ALB/docs` has an interactive page for the same endpoints. `/validate` takes `{"yaml": "..."}` and does the
parser and schema check without calling the model.

Load test, to watch the group scale out while you look at the CloudWatch dashboard:

```bash
python scripts/load_test.py http://$ALB --concurrency 64 --seconds 600
aws autoscaling describe-scaling-activities --auto-scaling-group-name k8s-llm-eval-web-asg --max-items 5
```

In our run (64 clients, 10 minutes, 7,545 requests, all HTTP 200) the group went from 2 to 4 instances after about six
and a half minutes, and back to 2 after the load stopped.

Offline tests: `pip install -r requirements.txt pytest httpx && PYTHONPATH=src pytest -q tests`

## Security notes

- Security groups: the load balancer accepts port 80, the web instances accept port 8000 only from the load balancer,
  the runner has no inbound rules, and outbound traffic is limited to ports 80 and 443.
- Two instance-profile roles (web and runner) plus a separate role for the Lambda function, each limited to what it
  needs. The web role can read `code/` and `processed/`, call Bedrock and write metrics. The runner role can also
  read and write `raw/`, `processed/` and `results/`.
- The S3 bucket blocks public access, only accepts HTTPS, is encrypted and versioned, and is kept when the stack is
  deleted. EBS volumes are encrypted and the instance metadata service requires tokens.

## Shutting things down

`./scripts/teardown.sh` deletes the stack but keeps the S3 bucket and the results. To pause work without deleting
anything, stop the runner with `aws ec2 stop-instances --instance-ids <id>` and start it again later.

## Limitations

- Only the Kubernetes problems (283 of the 337 CloudEval-YAML problems). Envoy and Istio are left out.
- Some unit tests pull images from public registries, so rate limits can cause failures that aren't the model's fault.
  Calibration removes the problems whose reference fails at calibration time, but not ones that fail later.
- One run per cell and 60 test problems. Bedrock isn't perfectly deterministic even at temperature 0, so set
  `evaluation.repeats: 3` if you want error bars.
- One NAT gateway, so outbound traffic from private subnets depends on a single Availability Zone.
- The load balancer only speaks HTTP; there is no domain or certificate.

## Team

Salah Elsherif, Karim Mohamed, Nour Ihab and Nagham Waleed. The report lists who worked on what.

## Credits

The benchmark and its metric code come from CloudEval-YAML (Xu et al., Alibaba Cloud and collaborators), MIT licence.
