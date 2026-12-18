"""Create WarmthGrid's emulated AWS resources in LocalStack (S3, SNS, SQS, EventBridge). Safe to re-run.

    backend/.venv/bin/python infra/local/localstack_setup.py [--every-minutes 5]

Everything is created on the local LocalStack endpoint (default http://127.0.0.1:4566), never in real AWS.
Prints the WG_* settings the API needs; none of them is a secret.
"""
from __future__ import annotations

import argparse
import json

import boto3

REGION = "ap-south-1"
BUCKET = "warmthgrid-local-snapshots"
TOPIC = "warmthgrid-alerts-local"
INBOX = "warmthgrid-alerts-inbox-local"      # subscribed to the topic: shows what SNS delivered (stands in for email)
QUEUE = "warmthgrid-scheduled-local"         # EventBridge rule target; the API consumes it
RULE = "warmthgrid-scheduled-local"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--endpoint", default="http://127.0.0.1:4566")
    ap.add_argument("--every-minutes", type=int, default=5)
    a = ap.parse_args()
    if not a.endpoint.startswith(("http://127.0.0.1", "http://localhost")):
        raise SystemExit("refusing: this script only talks to a LocalStack endpoint on this machine")
    kw = {"region_name": REGION, "endpoint_url": a.endpoint, "aws_access_key_id": "test", "aws_secret_access_key": "test"}
    s3, sns, sqs, ev = (boto3.client(x, **kw) for x in ("s3", "sns", "sqs", "events"))

    try:
        s3.create_bucket(Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": REGION})
    except s3.exceptions.BucketAlreadyOwnedByYou:
        pass
    s3.put_bucket_encryption(Bucket=BUCKET, ServerSideEncryptionConfiguration={
        "Rules": [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}]})
    s3.put_public_access_block(Bucket=BUCKET, PublicAccessBlockConfiguration={
        "BlockPublicAcls": True, "IgnorePublicAcls": True, "BlockPublicPolicy": True, "RestrictPublicBuckets": True})

    topic_arn = sns.create_topic(Name=TOPIC)["TopicArn"]
    inbox_url = sqs.create_queue(QueueName=INBOX)["QueueUrl"]
    inbox_arn = sqs.get_queue_attributes(QueueUrl=inbox_url, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
    sqs.set_queue_attributes(QueueUrl=inbox_url, Attributes={"Policy": json.dumps({"Version": "2012-10-17", "Statement": [{
        "Effect": "Allow", "Principal": {"Service": "sns.amazonaws.com"}, "Action": "sqs:SendMessage",
        "Resource": inbox_arn, "Condition": {"ArnEquals": {"aws:SourceArn": topic_arn}}}]})})
    if not any(x["Endpoint"] == inbox_arn for x in sns.list_subscriptions_by_topic(TopicArn=topic_arn)["Subscriptions"]):
        sns.subscribe(TopicArn=topic_arn, Protocol="sqs", Endpoint=inbox_arn, Attributes={"RawMessageDelivery": "false"})

    queue_url = sqs.create_queue(QueueName=QUEUE, Attributes={"VisibilityTimeout": "120"})["QueueUrl"]
    queue_arn = sqs.get_queue_attributes(QueueUrl=queue_url, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
    # path-style URL on the local endpoint, so nothing depends on public DNS for *.localstack.cloud
    queue_url = f"{a.endpoint.rstrip('/')}/{queue_arn.split(':')[4]}/{QUEUE}"
    rule_arn = ev.put_rule(Name=RULE, ScheduleExpression=f"rate({a.every_minutes} minute{'s' if a.every_minutes > 1 else ''})",
                           State="ENABLED", Description="WarmthGrid: refresh sources, snapshot to S3, alert by SNS")["RuleArn"]
    sqs.set_queue_attributes(QueueUrl=queue_url, Attributes={"Policy": json.dumps({"Version": "2012-10-17", "Statement": [{
        "Effect": "Allow", "Principal": {"Service": "events.amazonaws.com"}, "Action": "sqs:SendMessage",
        "Resource": queue_arn, "Condition": {"ArnEquals": {"aws:SourceArn": rule_arn}}}]})})
    ev.put_targets(Rule=RULE, Targets=[{"Id": "scheduled-run-queue", "Arn": queue_arn}])

    print("LocalStack resources ready (emulated, on this machine):")
    print(f"  S3 bucket   {BUCKET}\n  SNS topic   {topic_arn}\n  SNS inbox   {inbox_url}")
    print(f"  SQS queue   {queue_url}\n  EB rule     {rule_arn}  rate({a.every_minutes} min) -> queue")
    print("\nAdd to backend/.env:")
    print(f"WG_AWS_ENDPOINT_URL={a.endpoint}\nWG_SNAPSHOT_BUCKET={BUCKET}\nWG_ALERT_TOPIC_ARN={topic_arn}")
    print(f"WG_EVENTS_QUEUE_URL={queue_url}\nWG_EVENTS_RULE_NAME={RULE}")


if __name__ == "__main__":
    main()
