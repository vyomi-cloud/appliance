#!/usr/bin/env python3
"""GEN-TOOLS: tool list + tool-call training records for the Vyomi agent SLM.

Deterministic, seeded, stdlib only, no network.  Every tool is anchored to an action listed in
cmd/vyomi/mcp_matrix.json (clouds.<cloud>.services[].actions) or a CLI example in clouds.<cloud>.tools.cli.help;
build_tools() asserts this so the list can never drift from the real surface.
Outputs: data/tools.json, data/tools_heldout.json, data/tool_calls.jsonl
"""
import gzip, hashlib, json, os, random, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))  # appliance repo root
DATA = os.path.join(HERE, "..", "data")
SEED = 20261209

# ---------------------------------------------------------------- value pools
ADJ = ["blue", "quick", "silver", "prod", "dev", "stage", "demo", "alpha", "beta", "north", "metro", "core", "lab", "edge", "green"]
NOUN = ["orders", "billing", "images", "logs", "events", "reports", "users", "sessions", "backup", "archive", "inventory", "audit", "metrics", "uploads", "payments"]


def _name(rng, sep="-", extra=None):
    s = rng.choice(ADJ) + sep + rng.choice(NOUN)
    if extra:
        s += sep + extra
    if rng.random() < 0.5:
        s += sep + str(rng.randint(1, 99))
    return s


def _camel(rng):
    return rng.choice(ADJ).capitalize() + rng.choice(NOUN).capitalize()


def _hex(rng, n):
    return "".join(rng.choice("0123456789abcdef") for _ in range(n))


POOLS = {
    "bucket": lambda r: _name(r),
    "queue": lambda r: _name(r, "-", "queue") if r.random() < .5 else _name(r),
    "table": lambda r: _camel(r),
    "fn": lambda r: _name(r, "-", "handler") if r.random() < .5 else _name(r),
    "db": lambda r: _name(r, "-", "db"),
    "dbid": lambda r: _name(r, "-", "db"),
    "name": lambda r: _name(r),
    "key": lambda r: _name(r, "-", "key"),
    "secret": lambda r: "prod/" + r.choice(NOUN) + "/" + r.choice(["api-key", "db-password", "token", "webhook"]),
    "user": lambda r: r.choice(["alice", "bob", "carol", "dave", "erin", "frank", "grace", "heidi"]) + ("." + r.choice(["dev", "ops", "ml"]) if r.random() < .4 else ""),
    "role": lambda r: _camel(r) + "Role",
    "policy": lambda r: _camel(r) + "Policy",
    "policy_arn": lambda r: "arn:aws:iam::000000000000:policy/" + _camel(r) + "Policy",
    "rule": lambda r: _name(r, "-", "rule"),
    "bus": lambda r: _name(r, "-", "bus"),
    "vpc": lambda r: _name(r, "-", "vpc"),
    "rg": lambda r: "rg-" + r.choice(ADJ) + "-" + r.choice(["eastus", "app", "data", "net", "demo"]),
    "project": lambda r: r.choice(["acme", "demo", "labs", "sandbox", "shop", "data"]) + "-" + r.choice(["prod", "dev", "test", "play"]) + "-" + str(r.randint(100, 999)),
    "topic": lambda r: _name(r, "-", "topic") if r.random() < .5 else _name(r),
    "sub": lambda r: _name(r, "-", "sub"),
    "ns": lambda r: _name(r, "-", "ns"),
    "sa": lambda r: r.choice(ADJ).replace("-", "") + r.choice(NOUN) + "sa" + str(r.randint(10, 99)),
    "container": lambda r: r.choice(["images", "logs", "backups", "exports", "assets", "data"]) + ("-" + str(r.randint(1, 9)) if r.random() < .3 else ""),
    "vault": lambda r: "kv-" + r.choice(ADJ) + "-" + r.choice(["app", "prod", "dev", "core"]) + str(r.randint(1, 99)),
    "sqlserver": lambda r: "sql-" + r.choice(ADJ) + "-" + r.choice(NOUN),
    "app": lambda r: "func-" + r.choice(ADJ) + "-" + r.choice(NOUN),
    "region_aws": lambda r: r.choice(["us-east-1", "us-east-2", "us-west-2", "eu-west-1", "eu-central-1", "ap-south-1", "ap-southeast-1"]),
    "region_gcp": lambda r: r.choice(["us-central1", "us-east1", "europe-west1", "europe-west4", "asia-south1", "asia-east1"]),
    "zone_gcp": lambda r: r.choice(["us-central1-a", "us-east1-b", "europe-west1-b", "asia-south1-a", "europe-west4-c"]),
    "location": lambda r: r.choice(["eastus", "westus2", "westeurope", "northeurope", "centralindia", "southeastasia"]),
    "itype_aws": lambda r: r.choice(["t2.micro", "t3.small", "t3.medium", "m5.large", "c5.xlarge", "t3.nano"]),
    "itype_gcp": lambda r: r.choice(["e2-micro", "e2-small", "e2-medium", "n1-standard-1", "n2-standard-2"]),
    "vmsize": lambda r: r.choice(["Standard_B1s", "Standard_B2s", "Standard_D2s_v3", "Standard_DS1_v2", "Standard_D4s_v3"]),
    "dbclass": lambda r: r.choice(["db.t3.micro", "db.t3.small", "db.m5.large", "db.t3.medium"]),
    "dbtier": lambda r: r.choice(["db-f1-micro", "db-g1-small", "db-custom-2-7680"]),
    "engine": lambda r: r.choice(["postgres", "mysql", "mariadb"]),
    "runtime": lambda r: r.choice(["python3.12", "python3.11", "nodejs20.x", "nodejs18.x", "java21"]),
    "cidr": lambda r: "10.%d.0.0/16" % r.randint(0, 250),
    "subcidr": lambda r: "10.%d.%d.0/24" % (r.randint(0, 250), r.randint(0, 20)),
    "ami": lambda r: "ami-" + _hex(r, 8),
    "instid": lambda r: "i-" + _hex(r, 17),
    "vpcid": lambda r: "vpc-" + _hex(r, 8),
    "objkey": lambda r: r.choice(["reports", "exports", "uploads", "backup", "data", "img"]) + "/" + r.choice(NOUN) + r.choice([".csv", ".json", ".txt", ".png", ".log"]),
    "text": lambda r: r.choice(["hello world", "order 42 shipped", "ping", "nightly job done", "user signed up", "build finished", "test message"]),
    "plaintext": lambda r: r.choice(["my-secret-value", "hunter2-demo", "s3cr3t-demo", "db-pass-123", "sample payload"]),
    "ciphertext": lambda r: "AQIDAH" + _hex(r, 24),
    "secval": lambda r: r.choice(["s3cr3t-demo-1", "tok-" + _hex(r, 8), "pw-" + _hex(r, 6), "demo-api-key-" + _hex(r, 4)]),
    "pk": lambda r: r.choice(["order-", "user-", "item-", "cust-"]) + str(r.randint(1, 9999)),
    "count": lambda r: r.randint(1, 5),
    "days": lambda r: r.randint(7, 30),
    "storage": lambda r: r.choice([20, 50, 100]),
    "memory": lambda r: r.choice([128, 256, 512, 1024]),
    "role_name": lambda r: r.choice(["Reader", "Contributor", "Owner"]),
    "principal": lambda r: r.choice(["alice", "bob", "carol", "dave"]) + "@acme.example",
    "filter": lambda r: r.choice(["status = active", "category = books", "price > 20", "owner = alice"]),
    "port": lambda r: r.choice([22, 80, 443, 5432, 3306, 8080]),
}

SIMPLE_INT = {"count", "days", "storage", "memory", "port"}


class P:
    def __init__(self, name, pool, label, frags, req=True, typ="string", desc=None, enum=None, lo=None, hi=None):
        self.name, self.pool, self.label, self.frags, self.req = name, pool, label, frags, req
        self.typ = typ
        self.desc = desc or label
        self.enum = enum
        self.lo, self.hi = lo, hi

    def schema(self):
        s = {"type": self.typ, "description": self.desc}
        if self.typ == "string":
            s["minLength"] = 1
        if self.enum:
            s["enum"] = list(self.enum)
        if self.lo is not None:
            s["minimum"] = self.lo
        if self.hi is not None:
            s["maximum"] = self.hi
        return s

    def value(self, rng):
        v = POOLS[self.pool](rng)
        return v


def S(name, pool, label, frags, req=True, **kw):
    return P(name, pool, label, frags, req, "string", **kw)


def I(name, pool, label, frags, req=False, lo=1, hi=1000, **kw):
    return P(name, pool, label, frags, req, "integer", lo=lo, hi=hi, **kw)


# ------------------------------------------------------------- tool definitions
MUT_KINDS = {"create", "delete", "start", "stop", "update", "put", "invoke", "publish", "purge"}
TOOLS = []


def T(cloud, svc, action, kind, noun, desc, params, vps, tp, plural=None, check="actions"):
    TOOLS.append(dict(cloud=cloud, svc=svc, action=action, kind=kind, noun=noun, desc=desc, params=params,
                      vps=vps, tp=tp, plural=plural or noun + "s", check=check))


RA = S("region", "region_aws", "region", ["in {v}", "in the {v} region"], req=False, desc="AWS region, e.g. us-east-1")
# ---- AWS S3
T("aws", "s3", "ListBuckets", "list", "S3 bucket", "List all S3 buckets in the simulator.", [],
  ["list my S3 buckets", "show all S3 buckets", "what buckets do I have in S3"], None, check="cli:aws s3 ls")
T("aws", "s3", "CreateBucket", "create", "S3 bucket", "Create an S3 bucket.",
  [S("bucket", "bucket", "bucket name", ["named {v}", "called {v}", "with the name {v}"]), RA],
  ["create an S3 bucket", "make a new S3 bucket", "set up an S3 bucket"], "bucket")
T("aws", "s3", "PutObject", "put", "S3 object", "Upload a small text object to an S3 bucket.",
  [S("bucket", "bucket", "bucket name", ["into the bucket {v}", "to bucket {v}"]),
   S("key", "objkey", "object key", ["as {v}", "with key {v}"]),
   S("body", "text", "object content", ["containing \"{v}\"", "with the content \"{v}\""])],
  ["upload an object to S3", "put an object in S3", "store a file in S3"], "key")
T("aws", "s3", "GetObject", "get", "S3 object", "Read an object from an S3 bucket.",
  [S("bucket", "bucket", "bucket name", ["from bucket {v}", "in the bucket {v}"]),
   S("key", "objkey", "object key", ["with key {v}", "named {v}"])],
  ["get an object from S3", "download an S3 object", "read an object in S3"], "key")
T("aws", "s3", "DeleteObject", "delete", "S3 object", "Delete an object from an S3 bucket.",
  [S("bucket", "bucket", "bucket name", ["from bucket {v}", "in the bucket {v}"]),
   S("key", "objkey", "object key", ["with key {v}", "named {v}"])],
  ["delete an S3 object", "remove an object from S3", "erase an S3 object"], "key")
T("aws", "s3", "ListObjects", "list", "S3 object", "List the objects in an S3 bucket.",
  [S("bucket", "bucket", "bucket name", ["in bucket {v}", "in the bucket {v}", "inside {v}"])],
  ["list the objects", "show the files", "what objects are"], "bucket")
# ---- AWS EC2
T("aws", "ec2", "DescribeInstances", "list", "EC2 instance", "List EC2 instances.", [RA],
  ["list my EC2 instances", "show all EC2 instances", "what instances are running"], None, check="cli:aws ec2 describe-instances")
T("aws", "ec2", "RunInstances", "create", "EC2 instance", "Launch an EC2 instance.",
  [S("image_id", "ami", "AMI id", ["from {v}", "using the image {v}"]),
   S("instance_type", "itype_aws", "instance type", ["of type {v}", "as a {v}"]), RA,
   I("count", "count", "number of instances", ["x{v}", "{v} of them"], lo=1, hi=10)],
  ["launch an EC2 instance", "start a new EC2 instance", "spin up an EC2 instance"], "image_id", plural="EC2 instances")
T("aws", "ec2", "StartInstances", "start", "EC2 instance", "Start a stopped EC2 instance.",
  [S("instance_id", "instid", "instance id", ["{v}", "with id {v}"])],
  ["start EC2 instance", "boot up the instance", "power on instance"], "instance_id")
T("aws", "ec2", "StopInstances", "stop", "EC2 instance", "Stop a running EC2 instance.",
  [S("instance_id", "instid", "instance id", ["{v}", "with id {v}"])],
  ["stop EC2 instance", "shut down the instance", "power off instance"], "instance_id")
T("aws", "ec2", "TerminateInstances", "delete", "EC2 instance", "Terminate (permanently delete) an EC2 instance.",
  [S("instance_id", "instid", "instance id", ["{v}", "with id {v}"])],
  ["terminate EC2 instance", "destroy the instance", "delete instance"], "instance_id")
# ---- AWS IAM
T("aws", "iam", "ListUsers", "list", "IAM user", "List IAM users.", [],
  ["list IAM users", "show me all IAM users", "who are the IAM users"], None, check="cli:aws iam list-users")
T("aws", "iam", "CreateUser", "create", "IAM user", "Create an IAM user.",
  [S("user_name", "user", "user name", ["named {v}", "called {v}", "for {v}"])],
  ["create an IAM user", "add a new IAM user", "make an IAM user"], "user_name")
T("aws", "iam", "CreateRole", "create", "IAM role", "Create an IAM role.",
  [S("role_name", "role", "role name", ["named {v}", "called {v}"])],
  ["create an IAM role", "add a new IAM role", "make an IAM role"], "role_name")
T("aws", "iam", "CreatePolicy", "create", "IAM policy", "Create an IAM policy.",
  [S("policy_name", "policy", "policy name", ["named {v}", "called {v}"])],
  ["create an IAM policy", "add a new IAM policy", "make an IAM policy"], "policy_name")
T("aws", "iam", "AttachPolicy", "update", "IAM policy attachment", "Attach an IAM policy to a role.",
  [S("role_name", "role", "role name", ["to the role {v}", "to role {v}"]),
   S("policy_arn", "policy_arn", "policy ARN", ["using {v}", "with the policy {v}"])],
  ["attach an IAM policy", "attach a policy", "grant a policy"], "role_name")
# ---- AWS Lambda
T("aws", "lambda", "ListFunctions", "list", "Lambda function", "List Lambda functions.", [],
  ["list my Lambda functions", "show all Lambda functions", "what functions do I have in Lambda"], None, check="cli:aws lambda list-functions")
T("aws", "lambda", "CreateFunction", "create", "Lambda function", "Create a Lambda function.",
  [S("function_name", "fn", "function name", ["named {v}", "called {v}"]),
   S("runtime", "runtime", "runtime", ["with runtime {v}", "using {v}"]), RA],
  ["create a Lambda function", "deploy a new Lambda function", "make a Lambda function"], "function_name")
T("aws", "lambda", "Invoke", "invoke", "Lambda function", "Invoke a Lambda function with a text payload.",
  [S("function_name", "fn", "function name", ["named {v}", "called {v}", "{v}"]),
   S("payload", "text", "payload", ["with payload \"{v}\"", "passing \"{v}\""], req=False)],
  ["invoke the Lambda function", "run the Lambda function", "call the Lambda function"], "function_name")
T("aws", "lambda", "UpdateFunctionConfiguration", "update", "Lambda configuration", "Change a Lambda function's memory size.",
  [S("function_name", "fn", "function name", ["{v}", "named {v}"]),
   I("memory_mb", "memory", "memory in MB", ["to {v} MB", "to {v} MB of memory"], req=True, lo=128, hi=10240)],
  ["change the memory of the Lambda function", "resize the Lambda function", "update the Lambda memory for"], "function_name")
T("aws", "lambda", "PublishVersion", "publish", "Lambda version", "Publish a new version of a Lambda function.",
  [S("function_name", "fn", "function name", ["{v}", "named {v}"])],
  ["publish a new version of the Lambda function", "cut a Lambda version for", "publish a Lambda version of"], "function_name")
# ---- AWS SQS
T("aws", "sqs", "ListQueues", "list", "SQS queue", "List SQS queues.", [],
  ["list my SQS queues", "show all queues", "what queues exist in SQS"], None, check="cli:aws sqs list-queues")
T("aws", "sqs", "CreateQueue", "create", "SQS queue", "Create an SQS queue.",
  [S("queue_name", "queue", "queue name", ["named {v}", "called {v}"]), RA],
  ["create an SQS queue", "add a new SQS queue", "make a queue in SQS"], "queue_name")
T("aws", "sqs", "GetQueueUrl", "get", "SQS queue URL", "Get the URL of an SQS queue.",
  [S("queue_name", "queue", "queue name", ["for {v}", "of the queue {v}"])],
  ["get the SQS queue URL", "what is the URL", "look up the queue URL"], "queue_name")
T("aws", "sqs", "GetQueueAttributes", "get", "SQS queue attributes", "Describe the attributes of an SQS queue.",
  [S("queue_name", "queue", "queue name", ["for {v}", "of the queue {v}"])],
  ["describe the SQS queue attributes", "show the attributes", "get the attributes"], "queue_name")
T("aws", "sqs", "SendMessage", "publish", "SQS message", "Send a message to an SQS queue.",
  [S("queue_name", "queue", "queue name", ["to the queue {v}", "to {v}"]),
   S("message_body", "text", "message body", ["saying \"{v}\"", "with the body \"{v}\""])],
  ["send a message", "post a message", "enqueue a message"], "queue_name")
T("aws", "sqs", "ReceiveMessage", "query", "SQS message", "Receive messages from an SQS queue.",
  [S("queue_name", "queue", "queue name", ["from the queue {v}", "from {v}"]),
   I("max_messages", "count", "max messages", ["up to {v}", "at most {v}"], lo=1, hi=10)],
  ["receive messages", "pull messages", "read messages"], "queue_name", plural="SQS messages")
T("aws", "sqs", "PurgeQueue", "purge", "SQS queue", "Delete all messages in an SQS queue.",
  [S("queue_name", "queue", "queue name", ["{v}", "named {v}"])],
  ["purge the SQS queue", "empty the queue", "clear all messages in the queue"], "queue_name")
# ---- AWS DynamoDB
T("aws", "dynamodb", "ListTables", "list", "DynamoDB table", "List DynamoDB tables.", [],
  ["list my DynamoDB tables", "show all DynamoDB tables", "what tables are in DynamoDB"], None, check="cli:aws dynamodb list-tables")
T("aws", "dynamodb", "CreateTable", "create", "DynamoDB table", "Create a DynamoDB table with a string partition key.",
  [S("table_name", "table", "table name", ["named {v}", "called {v}"]),
   S("partition_key", "pk", "partition key attribute", [], req=False, desc="Name of the string partition key attribute (default id)")],
  ["create a DynamoDB table", "make a new DynamoDB table", "add a DynamoDB table"], "table_name")
T("aws", "dynamodb", "DescribeTable", "get", "DynamoDB table", "Describe a DynamoDB table.",
  [S("table_name", "table", "table name", ["{v}", "named {v}"])],
  ["describe the DynamoDB table", "show details of DynamoDB table", "get info on the DynamoDB table"], "table_name")
T("aws", "dynamodb", "PutItem", "put", "DynamoDB item", "Write an item to a DynamoDB table.",
  [S("table_name", "table", "table name", ["into {v}", "to the table {v}"]),
   S("item", "text", "item", [])],
  [], "table_name")
T("aws", "dynamodb", "GetItem", "get", "DynamoDB item", "Read one item by partition key from a DynamoDB table.",
  [S("table_name", "table", "table name", ["from {v}", "from the table {v}"]),
   S("key", "pk", "partition key value", ["with key {v}", "whose id is {v}"])],
  ["get an item", "fetch an item", "look up an item"], "table_name")
T("aws", "dynamodb", "DeleteItem", "delete", "DynamoDB item", "Delete one item by partition key from a DynamoDB table.",
  [S("table_name", "table", "table name", ["from {v}", "from the table {v}"]),
   S("key", "pk", "partition key value", ["with key {v}", "whose id is {v}"])],
  ["delete an item", "remove an item", "erase an item"], "table_name")
T("aws", "dynamodb", "Scan", "query", "DynamoDB item", "Scan a DynamoDB table and return its items.",
  [S("table_name", "table", "table name", ["{v}", "the table {v}"]),
   I("limit", "count", "item limit", ["limited to {v}", "first {v} only"], lo=1, hi=100)],
  ["scan the DynamoDB table", "dump the items of DynamoDB table", "show the items in"], "table_name", plural="DynamoDB items")
# ---- AWS API Gateway, RDS, KMS, Secrets, EventBridge, VPC
T("aws", "apigateway", "CreateRestApi", "create", "API Gateway REST API", "Create an API Gateway REST API.",
  [S("name", "name", "API name", ["named {v}", "called {v}"])],
  ["create a REST API in API Gateway", "make an API Gateway REST API", "add a new API in API Gateway"], "name")
T("aws", "apigateway", "CreateDeployment", "create", "API Gateway deployment", "Deploy an API Gateway REST API to a stage.",
  [S("rest_api_id", "vpcid", "REST API id", ["for API {v}", "of the API {v}"]),
   S("stage_name", "name", "stage name", ["to stage {v}", "on the stage {v}"])],
  ["deploy an API Gateway API", "create an API deployment", "publish an API to a stage"], "rest_api_id")
T("aws", "rds", "DescribeDBInstances", "list", "RDS instance", "List RDS DB instances.", [RA],
  ["list my RDS instances", "show all RDS databases", "what databases exist in RDS"], None, plural="RDS instances")
T("aws", "rds", "CreateDBInstance", "create", "RDS instance", "Create an RDS DB instance.",
  [S("db_instance_identifier", "dbid", "DB instance id", ["named {v}", "called {v}"]),
   S("engine", "engine", "engine", ["with the {v} engine", "running {v}"]),
   S("db_instance_class", "dbclass", "instance class", ["on {v}", "of class {v}"], req=False),
   I("allocated_storage_gb", "storage", "storage in GB", ["with {v} GB of storage", "with {v} GB"], lo=5, hi=1000)],
  ["create an RDS database", "launch an RDS instance", "set up an RDS DB"], "db_instance_identifier")
T("aws", "rds", "DeleteDBInstance", "delete", "RDS instance", "Delete an RDS DB instance.",
  [S("db_instance_identifier", "dbid", "DB instance id", ["{v}", "named {v}"])],
  ["delete the RDS database", "remove the RDS instance", "tear down the RDS DB"], "db_instance_identifier")
T("aws", "rds", "CreateDBSnapshot", "create", "RDS snapshot", "Create a snapshot of an RDS DB instance.",
  [S("db_instance_identifier", "dbid", "DB instance id", ["of {v}", "for the database {v}"]),
   S("snapshot_id", "name", "snapshot id", ["named {v}", "called {v}"])],
  ["take an RDS snapshot", "snapshot an RDS database", "create an RDS DB snapshot"], "snapshot_id")
T("aws", "kms", "ListKeys", "list", "KMS key", "List KMS keys.", [],
  ["list my KMS keys", "show all KMS keys", "what encryption keys exist in KMS"], None)
T("aws", "kms", "CreateKey", "create", "KMS key", "Create a KMS key.",
  [S("description", "key", "key description", ["described as {v}", "with the description {v}"], req=False)],
  ["create a KMS key", "make a new KMS key", "generate a KMS key"], "description")
T("aws", "kms", "DescribeKey", "get", "KMS key", "Describe a KMS key by alias or id.",
  [S("key_id", "key", "key id or alias", ["{v}", "with alias {v}"])],
  ["describe the KMS key", "show the KMS key", "get details of the KMS key"], "key_id")
T("aws", "kms", "Encrypt", "query", "KMS ciphertext", "Encrypt plaintext with a KMS key.",
  [S("key_id", "key", "key id or alias", ["with the key {v}", "using {v}"]),
   S("plaintext", "plaintext", "plaintext", ["the text \"{v}\"", "\"{v}\""])],
  ["encrypt with KMS", "KMS encrypt", "encrypt data using KMS"], "key_id")
T("aws", "kms", "Decrypt", "query", "KMS plaintext", "Decrypt ciphertext with KMS.",
  [S("ciphertext", "ciphertext", "ciphertext", ["the ciphertext {v}", "{v}"])],
  ["decrypt with KMS", "KMS decrypt", "decrypt this using KMS"], "ciphertext")
T("aws", "kms", "ScheduleKeyDeletion", "delete", "KMS key", "Schedule deletion of a KMS key.",
  [S("key_id", "key", "key id or alias", ["{v}", "with alias {v}"]),
   I("pending_window_days", "days", "waiting period in days", ["in {v} days", "after {v} days"], lo=7, hi=30)],
  ["schedule deletion of the KMS key", "delete the KMS key", "retire the KMS key"], "key_id")
T("aws", "secretsmanager", "ListSecrets", "list", "secret", "List Secrets Manager secrets.", [],
  ["list my secrets", "show all Secrets Manager secrets", "what secrets do I have"], None)
T("aws", "secretsmanager", "CreateSecret", "create", "secret", "Create a Secrets Manager secret.",
  [S("name", "secret", "secret name", ["named {v}", "called {v}"]),
   S("secret_string", "secval", "secret value", ["with the value {v}", "holding {v}"])],
  ["create a secret", "store a new secret", "add a Secrets Manager secret"], "name")
T("aws", "secretsmanager", "GetSecretValue", "get", "secret value", "Read the value of a Secrets Manager secret.",
  [S("secret_id", "secret", "secret name", ["{v}", "named {v}"])],
  ["get the secret value of", "read the secret", "fetch the secret"], "secret_id")
T("aws", "secretsmanager", "DeleteSecret", "delete", "secret", "Delete a Secrets Manager secret.",
  [S("secret_id", "secret", "secret name", ["{v}", "named {v}"])],
  ["delete the secret", "remove the secret", "drop the secret"], "secret_id")
T("aws", "eventbridge", "ListRules", "list", "EventBridge rule", "List EventBridge rules.", [],
  ["list my EventBridge rules", "show all EventBridge rules", "what rules exist in EventBridge"], None)
T("aws", "eventbridge", "PutRule", "create", "EventBridge rule", "Create or update an EventBridge rule on a schedule.",
  [S("name", "rule", "rule name", ["named {v}", "called {v}"]),
   S("schedule_expression", "name", "schedule", [], req=False, desc="Schedule such as rate(5 minutes)")],
  ["create an EventBridge rule", "add an EventBridge rule", "make a rule in EventBridge"], "name")
T("aws", "eventbridge", "DeleteRule", "delete", "EventBridge rule", "Delete an EventBridge rule.",
  [S("name", "rule", "rule name", ["{v}", "named {v}"])],
  ["delete the EventBridge rule", "remove the EventBridge rule", "drop the rule"], "name")
T("aws", "vpc", "CreateVpc", "create", "VPC", "Create a VPC.",
  [S("cidr_block", "cidr", "CIDR block", ["with CIDR {v}", "using the range {v}"])],
  ["create a VPC", "make a new VPC", "set up a VPC"], "cidr_block")
T("aws", "vpc", "CreateSubnet", "create", "subnet", "Create a subnet in a VPC.",
  [S("vpc_id", "vpcid", "VPC id", ["in {v}", "inside the VPC {v}"]),
   S("cidr_block", "subcidr", "CIDR block", ["with CIDR {v}", "using {v}"])],
  ["create a subnet", "add a subnet", "make a new subnet"], "cidr_block")
T("aws", "vpc", "CreateSecurityGroup", "create", "security group", "Create a security group in a VPC.",
  [S("group_name", "name", "group name", ["named {v}", "called {v}"]),
   S("vpc_id", "vpcid", "VPC id", ["in {v}", "in the VPC {v}"])],
  ["create a security group", "add a security group", "make a security group"], "group_name")

# ---- GCP
PJ = S("project", "project", "project id", ["in project {v}", "in the project {v}", "under {v}"], desc="GCP project id")
ZN = S("zone", "zone_gcp", "zone", ["in {v}", "in zone {v}"], desc="GCP zone")
T("gcp", "compute", "Instances.list", "list", "Compute Engine VM", "List Compute Engine instances in a project.", [PJ],
  ["list my Compute Engine VMs", "show all GCE instances", "what VMs exist"], None, plural="Compute Engine VMs")
T("gcp", "compute", "Instances.insert", "create", "Compute Engine VM", "Create a Compute Engine instance.",
  [S("name", "name", "instance name", ["named {v}", "called {v}"]), PJ, ZN,
   S("machine_type", "itype_gcp", "machine type", ["of type {v}", "as {v}"], req=False)],
  ["create a Compute Engine VM", "launch a GCE instance", "spin up a VM on Compute Engine"], "name")
T("gcp", "compute", "Instances.start", "start", "Compute Engine VM", "Start a Compute Engine instance.",
  [S("name", "name", "instance name", ["{v}", "named {v}"]), PJ, ZN],
  ["start the Compute Engine VM", "boot the GCE instance", "power on the VM"], "name")
T("gcp", "compute", "Instances.stop", "stop", "Compute Engine VM", "Stop a Compute Engine instance.",
  [S("name", "name", "instance name", ["{v}", "named {v}"]), PJ, ZN],
  ["stop the Compute Engine VM", "shut down the GCE instance", "power off the VM"], "name")
T("gcp", "compute", "Instances.delete", "delete", "Compute Engine VM", "Delete a Compute Engine instance.",
  [S("name", "name", "instance name", ["{v}", "named {v}"]), PJ, ZN],
  ["delete the Compute Engine VM", "remove the GCE instance", "destroy the VM"], "name")
T("gcp", "storage", "Buckets.list", "list", "Cloud Storage bucket", "List Cloud Storage buckets in a project.", [PJ],
  ["list my Cloud Storage buckets", "show all GCS buckets", "what buckets exist in Cloud Storage"], None)
T("gcp", "storage", "Buckets.insert", "create", "Cloud Storage bucket", "Create a Cloud Storage bucket.",
  [S("name", "bucket", "bucket name", ["named {v}", "called {v}"]), PJ,
   S("location", "region_gcp", "location", ["in {v}", "in the {v} region"], req=False)],
  ["create a Cloud Storage bucket", "make a GCS bucket", "add a new bucket in Cloud Storage"], "name")
T("gcp", "storage", "Buckets.delete", "delete", "Cloud Storage bucket", "Delete a Cloud Storage bucket.",
  [S("name", "bucket", "bucket name", ["{v}", "named {v}"])],
  ["delete the Cloud Storage bucket", "remove the GCS bucket", "drop the bucket in Cloud Storage"], "name")
T("gcp", "storage", "Objects.list", "list", "Cloud Storage object", "List objects in a Cloud Storage bucket.",
  [S("bucket", "bucket", "bucket name", ["in bucket {v}", "in {v}"])],
  ["list the objects in Cloud Storage", "show the GCS objects", "what files are"], "bucket")
T("gcp", "pubsub", "Topics.list", "list", "Pub/Sub topic", "List Pub/Sub topics in a project.", [PJ],
  ["list my Pub/Sub topics", "show all Pub/Sub topics", "what topics exist"], None)
T("gcp", "pubsub", "Topics.insert", "create", "Pub/Sub topic", "Create a Pub/Sub topic.",
  [S("name", "topic", "topic name", ["named {v}", "called {v}"]), PJ],
  ["create a Pub/Sub topic", "make a new Pub/Sub topic", "add a topic in Pub/Sub"], "name")
T("gcp", "pubsub", "Topics.publish", "publish", "Pub/Sub message", "Publish a message to a Pub/Sub topic.",
  [S("topic", "topic", "topic name", ["to the topic {v}", "to {v}"]), PJ,
   S("message", "text", "message", ["saying \"{v}\"", "with the data \"{v}\""])],
  ["publish a Pub/Sub message", "send a message to Pub/Sub", "post a Pub/Sub message"], "topic")
T("gcp", "pubsub", "Subscriptions.insert", "create", "Pub/Sub subscription", "Create a Pub/Sub subscription for a topic.",
  [S("name", "sub", "subscription name", ["named {v}", "called {v}"]),
   S("topic", "topic", "topic name", ["on the topic {v}", "for {v}"]), PJ],
  ["create a Pub/Sub subscription", "add a subscription in Pub/Sub", "subscribe to a Pub/Sub topic"], "name")
T("gcp", "cloudsql", "Instances.list", "list", "Cloud SQL instance", "List Cloud SQL instances in a project.", [PJ],
  ["list my Cloud SQL instances", "show all Cloud SQL databases", "what SQL instances exist"], None)
T("gcp", "cloudsql", "Instances.insert", "create", "Cloud SQL instance", "Create a Cloud SQL instance.",
  [S("name", "db", "instance name", ["named {v}", "called {v}"]), PJ,
   S("database_version", "engine", "engine", ["running {v}", "with {v}"], req=False, desc="postgres, mysql or mariadb"),
   S("tier", "dbtier", "tier", ["on tier {v}", "with tier {v}"], req=False)],
  ["create a Cloud SQL instance", "set up a Cloud SQL database", "launch a Cloud SQL instance"], "name")
T("gcp", "cloudsql", "Instances.delete", "delete", "Cloud SQL instance", "Delete a Cloud SQL instance.",
  [S("name", "db", "instance name", ["{v}", "named {v}"]), PJ],
  ["delete the Cloud SQL instance", "remove the Cloud SQL database", "drop the Cloud SQL instance"], "name")
T("gcp", "functions", "Functions.list", "list", "Cloud Function", "List Cloud Functions in a project.", [PJ],
  ["list my Cloud Functions", "show all Cloud Functions", "what functions exist in GCP"], None)
T("gcp", "functions", "Functions.invoke", "invoke", "Cloud Function", "Invoke a Cloud Function.",
  [S("name", "fn", "function name", ["{v}", "named {v}"]), PJ],
  ["invoke the Cloud Function", "run the Cloud Function", "call the Cloud Function"], "name")
T("gcp", "secretmanager", "projects.secrets.list", "list", "secret", "List Secret Manager secrets in a project.", [PJ],
  ["list my Secret Manager secrets", "show all GCP secrets", "what secrets exist in Secret Manager"], None)
T("gcp", "secretmanager", "projects.secrets.create", "create", "secret", "Create a Secret Manager secret.",
  [S("secret_id", "name", "secret id", ["named {v}", "called {v}"]), PJ],
  ["create a Secret Manager secret", "add a GCP secret", "make a new secret in Secret Manager"], "secret_id")
T("gcp", "firestore", "Documents.list", "list", "Firestore document", "List documents of a Firestore collection.",
  [S("collection", "table", "collection", ["in the collection {v}", "from {v}"]), PJ],
  ["list Firestore documents", "show the documents", "what documents are"], "collection")
T("gcp", "vpc", "Networks.list", "list", "VPC network", "List VPC networks in a project.", [PJ],
  ["list my VPC networks", "show all GCP networks", "what networks exist"], None)
T("gcp", "vpc", "Networks.insert", "create", "VPC network", "Create a VPC network.",
  [S("name", "vpc", "network name", ["named {v}", "called {v}"]), PJ],
  ["create a VPC network", "make a GCP network", "add a new VPC network"], "name")

# ---- Azure
RG = S("resource_group", "rg", "resource group", ["in resource group {v}", "in the resource group {v}", "under {v}"])
LC = S("location", "location", "location", ["in {v}", "in the {v} region"], req=False)
T("azure", "vm", "VirtualMachines_List", "list", "virtual machine", "List Azure virtual machines in a resource group.", [RG],
  ["list my Azure VMs", "show all virtual machines", "what VMs exist in Azure"], None)
T("azure", "vm", "VirtualMachines_CreateOrUpdate", "create", "virtual machine", "Create an Azure virtual machine.",
  [S("name", "name", "VM name", ["named {v}", "called {v}"]), RG, LC,
   S("vm_size", "vmsize", "VM size", ["of size {v}", "as a {v}"], req=False)],
  ["create an Azure VM", "launch a virtual machine", "spin up a VM in Azure"], "name")
T("azure", "vm", "VirtualMachines_Start", "start", "virtual machine", "Start an Azure virtual machine.",
  [S("name", "name", "VM name", ["{v}", "named {v}"]), RG],
  ["start the Azure VM", "boot the virtual machine", "power on the VM"], "name")
T("azure", "vm", "VirtualMachines_Deallocate", "stop", "virtual machine", "Deallocate (stop) an Azure virtual machine.",
  [S("name", "name", "VM name", ["{v}", "named {v}"]), RG],
  ["stop the Azure VM", "deallocate the virtual machine", "shut down the VM"], "name")
T("azure", "vm", "VirtualMachines_Delete", "delete", "virtual machine", "Delete an Azure virtual machine.",
  [S("name", "name", "VM name", ["{v}", "named {v}"]), RG],
  ["delete the Azure VM", "remove the virtual machine", "destroy the VM"], "name")
T("azure", "storage", "StorageAccounts_List", "list", "storage account", "List Azure storage accounts in a resource group.", [RG],
  ["list my storage accounts", "show all Azure storage accounts", "what storage accounts exist"], None)
T("azure", "storage", "StorageAccounts_Create", "create", "storage account", "Create an Azure storage account.",
  [S("name", "sa", "account name", ["named {v}", "called {v}"]), RG, LC],
  ["create a storage account", "make an Azure storage account", "add a new storage account"], "name")
T("azure", "storage", "StorageAccounts_Delete", "delete", "storage account", "Delete an Azure storage account.",
  [S("name", "sa", "account name", ["{v}", "named {v}"]), RG],
  ["delete the storage account", "remove the Azure storage account", "drop the storage account"], "name")
T("azure", "storage", "BlobContainers_Create", "create", "blob container", "Create a blob container in a storage account.",
  [S("account", "sa", "storage account", ["in the storage account {v}", "in account {v}"]),
   S("name", "container", "container name", ["named {v}", "called {v}"])],
  ["create a blob container", "make a container in Blob Storage", "add a blob container"], "name")
T("azure", "storage", "Blob_Put", "put", "blob", "Upload a text blob to a container.",
  [S("account", "sa", "storage account", ["in the storage account {v}", "in account {v}"]),
   S("container", "container", "container", ["to the container {v}", "into {v}"]),
   S("blob", "objkey", "blob name", ["as {v}", "named {v}"]),
   S("content", "text", "content", ["containing \"{v}\"", "with the content \"{v}\""])],
  ["upload a blob", "put a blob", "store a blob"], "blob")
T("azure", "storage", "Blob_Delete", "delete", "blob", "Delete a blob from a container.",
  [S("account", "sa", "storage account", ["in the storage account {v}", "in account {v}"]),
   S("container", "container", "container", ["from the container {v}", "in {v}"]),
   S("blob", "objkey", "blob name", ["named {v}", "called {v}"])],
  ["delete a blob", "remove a blob", "erase a blob"], "blob")
T("azure", "keyvault", "Vaults_List", "list", "key vault", "List Azure key vaults in a resource group.", [RG],
  ["list my key vaults", "show all Azure key vaults", "what vaults exist"], None)
T("azure", "keyvault", "Vaults_CreateOrUpdate", "create", "key vault", "Create an Azure key vault.",
  [S("name", "vault", "vault name", ["named {v}", "called {v}"]), RG, LC],
  ["create a key vault", "make an Azure key vault", "add a new key vault"], "name")
T("azure", "keyvault", "Secrets_Put", "put", "Key Vault secret", "Store a secret in an Azure key vault.",
  [S("vault", "vault", "vault name", ["in the vault {v}", "in {v}"]),
   S("secret_name", "name", "secret name", ["named {v}", "called {v}"]),
   S("value", "secval", "secret value", ["with the value {v}", "holding {v}"])],
  ["store a Key Vault secret", "set a secret in Key Vault", "save a secret in a key vault"], "secret_name")
T("azure", "keyvault", "Secrets_Get", "get", "Key Vault secret", "Read a secret from an Azure key vault.",
  [S("vault", "vault", "vault name", ["from the vault {v}", "in {v}"]),
   S("secret_name", "name", "secret name", ["named {v}", "called {v}"])],
  ["get a Key Vault secret", "read a secret from Key Vault", "fetch a key vault secret"], "secret_name")
T("azure", "sql", "Servers_List", "list", "SQL server", "List Azure SQL servers in a resource group.", [RG],
  ["list my Azure SQL servers", "show all SQL servers", "what SQL servers exist"], None)
T("azure", "sql", "Servers_CreateOrUpdate", "create", "SQL server", "Create an Azure SQL server.",
  [S("name", "sqlserver", "server name", ["named {v}", "called {v}"]), RG, LC],
  ["create an Azure SQL server", "make a SQL server", "add a new SQL server"], "name")
T("azure", "sql", "Databases_CreateOrUpdate", "create", "SQL database", "Create a database on an Azure SQL server.",
  [S("server", "sqlserver", "server name", ["on the server {v}", "on {v}"]),
   S("name", "db", "database name", ["named {v}", "called {v}"]), RG],
  ["create an Azure SQL database", "make a SQL database", "add a new SQL database"], "name")
T("azure", "sql", "Databases_Delete", "delete", "SQL database", "Delete a database from an Azure SQL server.",
  [S("server", "sqlserver", "server name", ["on the server {v}", "on {v}"]),
   S("name", "db", "database name", ["named {v}", "called {v}"]), RG],
  ["delete an Azure SQL database", "remove the SQL database", "drop the SQL database"], "name")
T("azure", "servicebus", "Namespaces_List", "list", "Service Bus namespace", "List Service Bus namespaces in a resource group.", [RG],
  ["list my Service Bus namespaces", "show all Service Bus namespaces", "what namespaces exist"], None)
T("azure", "servicebus", "Namespaces_CreateOrUpdate", "create", "Service Bus namespace", "Create a Service Bus namespace.",
  [S("name", "ns", "namespace name", ["named {v}", "called {v}"]), RG, LC],
  ["create a Service Bus namespace", "make a Service Bus namespace", "add a new Service Bus namespace"], "name")
T("azure", "servicebus", "Queues_CreateOrUpdate", "create", "Service Bus queue", "Create a queue in a Service Bus namespace.",
  [S("namespace", "ns", "namespace name", ["in the namespace {v}", "in {v}"]),
   S("name", "queue", "queue name", ["named {v}", "called {v}"]), RG],
  ["create a Service Bus queue", "make a queue in Service Bus", "add a new Service Bus queue"], "name")
T("azure", "servicebus", "Queues_Send", "publish", "Service Bus message", "Send a message to a Service Bus queue.",
  [S("namespace", "ns", "namespace name", ["in the namespace {v}", "in {v}"]),
   S("queue", "queue", "queue name", ["to the queue {v}", "to {v}"]),
   S("message", "text", "message", ["saying \"{v}\"", "with the body \"{v}\""])],
  ["send a Service Bus message", "post a message to Service Bus", "enqueue a Service Bus message"], "queue")
T("azure", "vnet", "VirtualNetworks_List", "list", "virtual network", "List Azure virtual networks in a resource group.", [RG],
  ["list my virtual networks", "show all Azure VNets", "what virtual networks exist"], None)
T("azure", "vnet", "VirtualNetworks_CreateOrUpdate", "create", "virtual network", "Create an Azure virtual network.",
  [S("name", "vpc", "network name", ["named {v}", "called {v}"]), RG,
   S("address_prefix", "cidr", "address prefix", ["with address space {v}", "using {v}"]), LC],
  ["create a virtual network", "make an Azure VNet", "add a new virtual network"], "name")
T("azure", "functionapp", "WebApps_List", "list", "function app", "List Azure function apps in a resource group.", [RG],
  ["list my function apps", "show all Azure Functions apps", "what function apps exist"], None)
T("azure", "functionapp", "WebApps_Delete", "delete", "function app", "Delete an Azure function app.",
  [S("name", "app", "app name", ["{v}", "named {v}"]), RG],
  ["delete the function app", "remove the Azure function app", "drop the function app"], "name")
T("azure", "cosmos", "DatabaseAccounts_List", "list", "Cosmos DB account", "List Cosmos DB accounts in a resource group.", [RG],
  ["list my Cosmos DB accounts", "show all Cosmos accounts", "what Cosmos DB accounts exist"], None)
T("azure", "cosmos", "DatabaseAccounts_CreateOrUpdate", "create", "Cosmos DB account", "Create a Cosmos DB account.",
  [S("name", "sa", "account name", ["named {v}", "called {v}"]), RG, LC],
  ["create a Cosmos DB account", "make a Cosmos account", "add a new Cosmos DB account"], "name")
T("azure", "rbac", "RoleAssignments_Create", "create", "role assignment", "Assign an Azure role to a principal.",
  [S("principal", "principal", "principal", ["to {v}", "for {v}"]),
   S("role", "role_name", "role", ["the {v} role", "{v} access"]), RG],
  ["assign a role", "grant a role", "give someone a role"], "principal")
T("azure", "eventgrid", "Topics_List", "list", "Event Grid topic", "List Event Grid topics in a resource group.", [RG],
  ["list my Event Grid topics", "show all Event Grid topics", "what Event Grid topics exist"], None)
T("azure", "eventgrid", "Topics_CreateOrUpdate", "create", "Event Grid topic", "Create an Event Grid topic.",
  [S("name", "topic", "topic name", ["named {v}", "called {v}"]), RG, LC],
  ["create an Event Grid topic", "make an Event Grid topic", "add a new Event Grid topic"], "name")
T("azure", "apim", "ApiManagementService_List", "list", "API Management service", "List API Management services in a resource group.", [RG],
  ["list my API Management services", "show all APIM services", "what API Management instances exist"], None)
T("azure", "apim", "ApiManagementService_Delete", "delete", "API Management service", "Delete an API Management service.",
  [S("name", "name", "service name", ["{v}", "named {v}"]), RG],
  ["delete the API Management service", "remove the APIM service", "tear down the APIM instance"], "name")


# DynamoDB PutItem uses a free-form object; patched after the table (see build_tools)
def _fix_dynamo():
    for t in TOOLS:
        if t["action"] == "PutItem":
            item = P("item", "pk", "item", [], True, "object", desc="Item attributes as a JSON object; must include the partition key id")
            t["params"][1] = item
            t["vps"] = ["write an item to DynamoDB", "put an item", "add an item"]


# ------------------------------------------------------------------- builders
def tool_name(t):
    act = re.sub(r"[^A-Za-z0-9]+", "_", re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", t["action"])).strip("_").lower()
    return "%s_%s_%s" % (t["cloud"], t["svc"], act)


def load_matrix():
    m = json.load(open(os.path.join(ROOT, "cmd/vyomi/mcp_matrix.json")))
    caps = json.load(gzip.open(os.path.join(ROOT, "cmd/vyomi/mcp_caps.json.gz")))
    return m, caps


def build_tools():
    _fix_dynamo()
    m, caps = load_matrix()
    out = []
    names = set()
    for t in TOOLS:
        cl = m["clouds"][t["cloud"]]
        svc = [s for s in cl["services"] if s["id"] == t["svc"]]
        assert svc, ("service not in matrix", t["cloud"], t["svc"])
        if t["check"] == "actions":
            assert t["action"] in svc[0].get("actions", []), ("action not in matrix", t["cloud"], t["svc"], t["action"])
            src = "cmd/vyomi/mcp_matrix.json#clouds.%s.services.%s.actions.%s" % (t["cloud"], t["svc"], t["action"])
        else:
            cmd = t["check"].split(":", 1)[1]
            assert any(cmd in h for h in cl["tools"]["cli"]["help"]), ("cli example not in matrix", cmd)
            src = "cmd/vyomi/mcp_matrix.json#clouds.%s.tools.cli.help[%s]" % (t["cloud"], cmd)
        # capability file exists for the service (grounding)
        n = tool_name(t)
        assert n not in names, n
        names.add(n)
        props = {p.name: p.schema() for p in t["params"]}
        req = [p.name for p in t["params"] if p.req]
        sch = {"type": "object", "properties": props, "required": req, "additionalProperties": False}
        out.append({"name": n, "description": t["desc"], "parameters": sch, "cloud": t["cloud"],
                    "mutating": t["kind"] in MUT_KINDS, "source": src})
    return out


def is_heldout(name):
    return int(hashlib.sha256(name.encode()).hexdigest(), 16) % 10 == 0


# --------------------------------------------------------- JSON-schema subset validator
def validate(value, schema, path="$"):
    """Returns a list of error strings (empty = valid). Subset: type object/string/integer/boolean/array/number,
    properties, required, additionalProperties:false, enum, minLength, minimum, maximum, items."""
    errs = []
    ty = schema.get("type")
    if ty == "object":
        if not isinstance(value, dict):
            return [path + ": not an object"]
        props = schema.get("properties")
        for r in schema.get("required", []):
            if r not in value:
                errs.append("%s: missing required %s" % (path, r))
        if props is not None:
            for k, v in value.items():
                if k not in props:
                    if schema.get("additionalProperties") is False:
                        errs.append("%s: unexpected property %s" % (path, k))
                else:
                    errs += validate(v, props[k], path + "." + k)
    elif ty == "string":
        if not isinstance(value, str):
            return [path + ": not a string"]
        if len(value) < schema.get("minLength", 0):
            errs.append(path + ": too short")
        if "enum" in schema and value not in schema["enum"]:
            errs.append(path + ": not in enum")
    elif ty == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            return [path + ": not an integer"]
        if "minimum" in schema and value < schema["minimum"]:
            errs.append(path + ": below minimum")
        if "maximum" in schema and value > schema["maximum"]:
            errs.append(path + ": above maximum")
    elif ty == "boolean":
        if not isinstance(value, bool):
            errs.append(path + ": not a boolean")
    elif ty == "array":
        if not isinstance(value, list):
            return [path + ": not an array"]
        for i, v in enumerate(value):
            if "items" in schema:
                errs += validate(v, schema["items"], "%s[%d]" % (path, i))
    else:
        errs.append(path + ": unsupported type %r" % ty)
    return errs


# ---------------------------------------------------------------- record builders
OPENERS = ["", "", "", "please ", "can you ", "could you ", "I need you to ", "hey, ", "I want to ", "go ahead and ", "i'd like you to "]
TAILS = ["", "", "", " please", " for me", " in the simulator", " thanks"]
YES = ["yes", "yes", "yes, go ahead", "yes please", "confirmed", "do it", "y", "sure, proceed", "go ahead"]
NO = ["no", "no, cancel that", "stop, don't do it", "cancel", "never mind"]
ASKS = ["Which {label} should I use? I need it to {vp}.",
        "I need the {label} before I can {vp}. What should it be?",
        "What {label} do you want? I don't want to guess it.",
        "Sure, but I'm missing the {label}. Which one?"]


def js(o):
    return json.dumps(o, separators=(",", ":"), ensure_ascii=False)


def render_args(spec, rng, include_optional=None, skip=None):
    """Returns (args dict, [fragment strings]) with fragments in param order."""
    args, frags = {}, []
    for p in spec["params"]:
        if skip == p.name:
            continue
        if not p.req:
            if not p.frags or rng.random() > (0.55 if include_optional is None else include_optional):
                continue
        if p.typ == "object":
            v = {"id": POOLS["pk"](rng), "name": POOLS["name"](rng), "qty": rng.randint(1, 50)}
            args[p.name] = v
            frags.append("with the item " + js(v))
            continue
        if p.typ == "integer":
            v = POOLS[p.pool](rng)
            v = max(p.lo or 0, min(p.hi or v, v))
        else:
            v = p.value(rng)
        args[p.name] = v
        if p.frags:
            frags.append(rng.choice(p.frags).replace("{v}", str(v)))
    return args, frags


def sentence(spec, rng, args_frags, vp=None):
    vp = vp or rng.choice(spec["vps"])
    return vp, (vp + " " + " ".join(args_frags)).strip()


def request_text(spec, rng, frags):
    vp, body = sentence(spec, rng, frags)
    # keep fragments verbatim; wrap with opener/tail
    op = rng.choice(OPENERS)
    txt = op + body + rng.choice(TAILS)
    if op == "" and rng.random() < .2:
        txt = txt[0].upper() + txt[1:]
    return vp, txt


def confirm_text(spec, rng, vp, frags):
    tgt = (" " + " ".join(frags)).rstrip()
    forms = ["I'll {vp}{t}. This changes your simulator. Shall I proceed? (yes/no)",
             "To confirm: {vp}{t}. Reply yes to go ahead.",
             "Please confirm before I act: {vp}{t}. Proceed? (yes/no)",
             "Just checking: you want me to {vp}{t}. Should I run it? (yes/no)"]
    return rng.choice(forms).format(vp=vp, t=tgt)


def result_for(spec, args, rng):
    k, tp = spec["kind"], spec["tp"]
    nm = args.get(tp) if tp else None
    if isinstance(nm, dict):
        nm = None
    if k == "list":
        items = [POOLS[rng.choice(["bucket", "name", "fn", "db"])](rng) for _ in range(rng.randint(0, 4))]
        items = sorted(set(items))
        return {"count": len(items), "items": items}, items
    if k == "create":
        return {"status": "created", "name": nm}, None
    if k == "delete":
        return {"status": "deleted", "name": nm}, None
    if k == "start":
        return {"status": "running", "name": nm}, None
    if k == "stop":
        return {"status": "stopped", "name": nm}, None
    if k == "get":
        return {"name": nm, "status": rng.choice(["available", "active", "ready"])}, None
    if k == "query":
        n = rng.randint(0, 3)
        items = [POOLS["pk"](rng) for _ in range(n)]
        return {"count": n, "items": items}, items
    return {"status": "ok", "name": nm}, None


def summary_for(spec, args, res, items, rng):
    k, n, nm = spec["kind"], spec["noun"], res.get("name")
    tgt = (" " + str(nm)) if nm else ""
    if k in ("list", "query"):
        pl = spec["plural"]
        if not items:
            return "No %s found." % pl
        return "Found %d %s: %s." % (len(items), pl if len(items) != 1 else n, ", ".join(items))
    if k == "create":
        return "Created the %s %s." % (n, nm)
    if k == "delete":
        return "Deleted the %s %s." % (n, nm)
    if k == "start":
        return "Started the %s %s; it is now running." % (n, nm)
    if k == "stop":
        return "Stopped the %s %s; it is now stopped." % (n, nm)
    if k == "get":
        return "The %s %s is %s." % (n, nm, res["status"])
    return "Done: %s on %s completed with status %s." % (spec["action"], nm, res["status"])


def pick_tools(spec_name, pool_names, rng):
    d = rng.sample([n for n in pool_names if n != spec_name], 5) + [spec_name]
    rng.shuffle(d)
    return d


def generate(tools, specs):
    sysmsg = open(os.path.join(DATA, "system_prompt.txt"), encoding="utf-8").read().strip()
    train = [(tool_name(s), s) for s in specs if not is_heldout(tool_name(s))]
    names = [n for n, _ in train]
    recs = []
    seen = set()
    counter = [0]

    def add(pat, n, s, msgs, rng):
        # dedupe by the user-visible conversation
        key = n + "|" + "|".join(m["content"] for m in msgs if m["role"] == "user")
        if key in seen:
            return False
        seen.add(key)
        counter[0] += 1
        recs.append({"id": "tool-%06d" % counter[0], "kind": "tool", "cloud": s["cloud"], "pattern": pat,
                     "tools": pick_tools(n, names, rng),
                     "messages": [{"role": "system", "content": sysmsg}] + msgs,
                     "source": [t for t in tools if t["name"] == n][0]["source"], "facts": ["tool:" + n]})
        return True

    def call(n, args):
        return {"role": "assistant", "content": js({"tool": n, "arguments": args})}

    for n, s in train:
        rng = random.Random("%s|%s" % (SEED, n))
        mut = s["kind"] in MUT_KINDS
        reqs = [p for p in s["params"] if p.req]

        def attempt(fn, want, cap=60):
            got = 0
            for _ in range(cap):
                if got >= want:
                    break
                if fn():
                    got += 1

        # (a)/(b): direct call for read-only; confirm -> yes -> call for mutating
        def single():
            args, frags = render_args(s, rng)
            vp, txt = request_text(s, rng, frags)
            msgs = [{"role": "user", "content": txt}]
            if not mut:
                msgs.append(call(n, args))
                return add("a", n, s, msgs, rng)
            msgs.append({"role": "assistant", "content": confirm_text(s, rng, vp, frags)})
            if rng.random() < 0.12:
                msgs.append({"role": "user", "content": rng.choice(NO)})
                msgs.append({"role": "assistant", "content": rng.choice(
                    ["Okay, I won't do that. Nothing was changed.", "Understood, cancelled. No changes were made.",
                     "No problem, I've dropped it. Nothing was changed."])})
                return add("b", n, s, msgs, rng)
            msgs.append({"role": "user", "content": rng.choice(YES)})
            msgs.append(call(n, args))
            return add("b", n, s, msgs, rng)
        attempt(single, 10)

        # (c): missing required argument -> ask; sometimes continue after the user supplies it
        for p in reqs:
            def missing():
                args, frags = render_args(s, rng, skip=p.name)
                vp, txt = request_text(s, rng, frags)
                ask = rng.choice(ASKS).format(label=p.label, vp=vp)
                msgs = [{"role": "user", "content": txt}, {"role": "assistant", "content": ask}]
                if rng.random() < 0.5:
                    return add("c", n, s, msgs, rng)
                # user supplies the value
                full, _ = render_args(s, rng, include_optional=0)
                if p.typ == "object":
                    return False
                v = p.value(rng) if p.typ == "string" else max(p.lo or 0, min(p.hi or 9, POOLS[p.pool](rng)))
                args = dict(args)
                args[p.name] = v
                args = {q.name: args[q.name] for q in s["params"] if q.name in args}
                msgs.append({"role": "user", "content": rng.choice(["{v}", "use {v}", "it's {v}", "{v} please"]).replace("{v}", str(v))})
                if mut:
                    all_frags = list(frags) + ([rng.choice(p.frags).replace("{v}", str(v))] if p.frags else [])
                    msgs.append({"role": "assistant", "content": confirm_text(s, rng, vp, all_frags)})
                    msgs.append({"role": "user", "content": rng.choice(YES)})
                msgs.append(call(n, args))
                return add("c", n, s, msgs, rng)
            attempt(missing, 4 if len(reqs) <= 2 else 3)

        # (d): call -> tool result -> summary
        def with_result():
            args, frags = render_args(s, rng)
            vp, txt = request_text(s, rng, frags)
            res, items = result_for(s, args, rng)
            msgs = [{"role": "user", "content": txt}]
            if mut:
                msgs.append({"role": "assistant", "content": confirm_text(s, rng, vp, frags)})
                msgs.append({"role": "user", "content": rng.choice(YES)})
            msgs.append(call(n, args))
            msgs.append({"role": "tool", "content": js(res)})
            msgs.append({"role": "assistant", "content": summary_for(s, args, res, items, rng)})
            return add("d", n, s, msgs, rng)
        attempt(with_result, 6)
    return recs


def main():
    tools = build_tools()
    specs = TOOLS
    held = sorted(t["name"] for t in tools if is_heldout(t["name"]))
    recs = generate(tools, specs)
    os.makedirs(DATA, exist_ok=True)
    with open(os.path.join(DATA, "tools.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(tools, f, indent=1, ensure_ascii=False)
        f.write("\n")
    with open(os.path.join(DATA, "tools_heldout.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(held, f, indent=1)
        f.write("\n")
    with open(os.path.join(DATA, "tool_calls.jsonl"), "w", encoding="utf-8", newline="\n") as f:
        for r in recs:
            f.write(js(r) + "\n")
    return tools, held, recs


if __name__ == "__main__":
    tools, held, recs = main()
    from collections import Counter
    print("tools", len(tools), Counter((t["cloud"], t["mutating"]) for t in tools), "heldout", len(held))
    print("records", len(recs), Counter(r["pattern"] for r in recs))
