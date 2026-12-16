#!/usr/bin/env python3
"""Create a small, fictional multi-repository estate used to smoke-test the
toolkit end to end: a React front end, an API gateway, a Java order service,
a Node inventory service, a Python payment service, a reporting batch, a
business SOP (markdown + docx) and a Jira CSV export.

Usage: python3 make_fixture.py <target-dir>
"""

import os
import subprocess
import sys
import zipfile

FILES = {
    "order-web": {
        "package.json": '{"name": "order-web", "dependencies": {"react": "^18.2.0", "react-router-dom": "^6.20.0", "axios": "^1.6.0", "i18next": "^23.0.0"}}',
        "src/App.tsx": """import { Routes, Route } from 'react-router-dom';
import OrderList from './pages/OrderList';
import OrderDetail from './pages/OrderDetail';
import NewOrder from './pages/NewOrder';
import RefundQueue from './pages/RefundQueue';

export default function App() {
  return (
    <Routes>
      <Route path="/orders" element={<OrderList />} />
      <Route path="/orders/:orderId" element={<OrderDetail />} />
      <Route path="/orders/new" element={<NewOrder />} />
      <Route path="/admin/refunds" element={<RefundQueue />} />
    </Routes>
  );
}
""",
        "src/api/client.ts": """import axios from 'axios';
export const api = axios.create({ baseURL: '/api' });
export const listOrders = () => api.get('/api/orders');
export const getOrder = (id: string) => api.get(`/api/orders/${id}`);
export const createOrder = (body: unknown) => api.post('/api/orders', body);
export const cancelOrder = (id: string) => api.put(`/api/orders/${id}/cancel`);
export const requestRefund = (body: unknown) => api.post('/api/refunds', body);
""",
        "src/pages/NewOrder.tsx": """import { createOrder } from '../api/client';
export default function NewOrder() {
  return (
    <form onSubmit={submit}>
      <h1>Create order</h1>
      <label>Customer number</label>
      <input name="customerId" type="text" required />
      <label>Product SKU</label>
      <input name="sku" type="text" required />
      <label>Quantity</label>
      <input name="quantity" type="number" min="1" max="50" required />
      <select name="deliveryOption"><option>Standard</option><option>Express</option></select>
      <button type="submit" onClick={submit}>Place order</button>
    </form>
  );
}
""",
        "src/pages/OrderDetail.tsx": """import { getOrder, cancelOrder } from '../api/client';
export default function OrderDetail() {
  return (<div><h1>Order details</h1><th>Status</th><th>Total</th>
    <button onClick={() => cancelOrder(id)}>Cancel order</button></div>);
}
""",
        "src/pages/RefundQueue.tsx": """import { requestRefund } from '../api/client';
export default function RefundQueue() {
  return (<div><h1>Refund requests</h1><label>Refund amount</label><input name="amount" type="number" required />
    <textarea name="reason" required></textarea><button onClick={submit}>Submit refund</button></div>);
}
""",
        "src/pages/OrderList.tsx": "export default function OrderList() { return <div><h1>Orders</h1></div>; }\n",
        "src/i18n/en.json": '{"orders": {"title": "Orders", "cancel": "Cancel order"}, "refund": {"title": "Refund requests"}}',
    },
    "api-gateway": {
        "pom.xml": "<project><artifactId>api-gateway</artifactId><dependencies><dependency><artifactId>spring-cloud-starter-gateway</artifactId></dependency></dependencies></project>",
        "src/main/resources/application.yml": """spring:
  application:
    name: api-gateway
  cloud:
    gateway:
      routes:
        - id: orders
          uri: lb://order-service
          predicates:
            - Path=/api/orders/**
        - id: refunds
          uri: lb://payment-service
          predicates:
            - Path=/api/refunds/**
""",
        "src/main/java/com/larkspur/gateway/GatewayApplication.java": """package com.larkspur.gateway;
@SpringBootApplication
public class GatewayApplication { public static void main(String[] a) { } }
""",
    },
    "order-service": {
        "pom.xml": """<project><artifactId>order-service</artifactId><dependencies>
<dependency><artifactId>spring-boot-starter-web</artifactId></dependency>
<dependency><artifactId>spring-boot-starter-data-jpa</artifactId></dependency>
<dependency><artifactId>spring-kafka</artifactId></dependency>
<dependency><artifactId>spring-cloud-starter-openfeign</artifactId></dependency>
<dependency><artifactId>spring-boot-starter-security</artifactId></dependency>
<dependency><artifactId>flyway-core</artifactId></dependency></dependencies></project>""",
        "src/main/resources/application.yml": """spring:
  application:
    name: order-service
  datasource:
    url: jdbc:postgresql://orders-db:5432/orders
    username: orders
    password: s3cr3tPassw0rd
tax:
  provider:
    base-url: https://api.taxcalc.example.net/v2
orders:
  unpaid-cancel-hours: 24
  topic: order.created
""",
        "src/main/java/com/larkspur/orders/OrderApplication.java": """package com.larkspur.orders;
@SpringBootApplication
@EnableFeignClients
public class OrderApplication { public static void main(String[] args) { } }
""",
        "src/main/java/com/larkspur/orders/api/OrderController.java": """package com.larkspur.orders.api;

@RestController
@RequestMapping("/api/orders")
public class OrderController {
    private final OrderService service;

    @GetMapping
    @PreAuthorize("hasAnyRole('CLERK','SUPERVISOR')")
    public List<OrderDto> list() { return service.list(); }

    @GetMapping("/{orderId}")
    public OrderDto get(@PathVariable String orderId) { return service.get(orderId); }

    @PostMapping
    @PreAuthorize("hasRole('CLERK')")
    public OrderDto create(@Valid @RequestBody CreateOrderRequest req) { return service.create(req); }

    @PutMapping("/{orderId}/cancel")
    @PreAuthorize("hasRole('SUPERVISOR')")
    public OrderDto cancel(@PathVariable String orderId) { return service.cancel(orderId); }
}
""",
        "src/main/java/com/larkspur/orders/api/CreateOrderRequest.java": """package com.larkspur.orders.api;
public class CreateOrderRequest {
    @NotBlank(message = "Customer number is required")
    private String customerId;
    @NotBlank
    private String sku;
    @Min(1) @Max(50)
    private int quantity;
}
""",
        "src/main/java/com/larkspur/orders/domain/Order.java": """package com.larkspur.orders.domain;

@Entity
@Table(name = "orders")
public class Order {
    @Id
    @Column(name = "order_id")
    private String id;
    @Column(name = "customer_id", nullable = false)
    private String customerId;
    @Enumerated(EnumType.STRING)
    private OrderStatus status;
    private BigDecimal total;
    @OneToMany(mappedBy = "order")
    private List<OrderLine> lines;
}
""",
        "src/main/java/com/larkspur/orders/domain/OrderStatus.java": """package com.larkspur.orders.domain;
public enum OrderStatus { NEW, RESERVED, PAID, SHIPPED, CANCELLED }
""",
        "src/main/java/com/larkspur/orders/service/OrderService.java": """package com.larkspur.orders.service;

@Service
public class OrderService {
    public static final String ORDER_CREATED_TOPIC = "order.created";
    public static final int MAX_LINES_PER_ORDER_LIMIT = 20;
    private final KafkaTemplate<String, OrderEvent> kafkaTemplate;
    private final InventoryClient inventory;
    private final RestTemplate restTemplate;
    @Value("${tax.provider.base-url}") private String taxBaseUrl;
    @Value("${orders.unpaid-cancel-hours}") private int unpaidCancelHours;

    @Transactional
    public OrderDto create(CreateOrderRequest req) {
        StockDto stock = inventory.getStock(req.getSku());
        if (stock.getAvailable() < req.getQuantity()) {
            throw new BusinessException("Insufficient stock for the requested quantity");
        }
        TaxRate rate = restTemplate.getForObject(taxBaseUrl + "/rates/" + req.getRegion(), TaxRate.class);
        Order order = new Order();
        order.setStatus(OrderStatus.NEW);
        repository.save(order);
        kafkaTemplate.send(ORDER_CREATED_TOPIC, new OrderEvent(order));
        return OrderDto.from(order);
    }

    @Transactional
    public OrderDto cancel(String orderId) {
        Order order = repository.findById(orderId).orElseThrow();
        if (order.getStatus() == OrderStatus.SHIPPED) {
            throw new BusinessException("Shipped orders cannot be cancelled");
        }
        order.setStatus(OrderStatus.CANCELLED);
        return OrderDto.from(order);
    }

    @Scheduled(cron = "0 0 * * * *")
    public void cancelUnpaidOrders() {
        List<Order> stale = repository.findUnpaidOlderThanHours(unpaidCancelHours);
        stale.forEach(o -> o.setStatus(OrderStatus.CANCELLED));
    }
}
""",
        "src/main/java/com/larkspur/orders/client/InventoryClient.java": """package com.larkspur.orders.client;

@FeignClient(name = "inventory-service")
public interface InventoryClient {
    @GetMapping("/api/stock/{sku}")
    StockDto getStock(@PathVariable("sku") String sku);
}
""",
        "src/main/java/com/larkspur/orders/repo/OrderRepository.java": """package com.larkspur.orders.repo;
public interface OrderRepository extends JpaRepository<Order, String> {
    @Query("select o from Order o where o.status = 'NEW' and o.createdAt < :cutoff")
    List<Order> findUnpaidOlderThanHours(int hours);
}
""",
        "src/main/resources/db/migration/V1__init.sql": """CREATE TABLE orders (
  order_id VARCHAR(36) PRIMARY KEY,
  customer_id VARCHAR(36) NOT NULL,
  status VARCHAR(20) NOT NULL,
  total NUMERIC(12,2),
  created_at TIMESTAMP NOT NULL
);
CREATE TABLE order_line (
  line_id VARCHAR(36) PRIMARY KEY,
  order_id VARCHAR(36) NOT NULL REFERENCES orders(order_id),
  sku VARCHAR(40) NOT NULL,
  quantity INT NOT NULL CHECK (quantity > 0)
);
""",
        "src/test/java/com/larkspur/orders/OrderServiceTest.java": """class OrderServiceTest {
  @Test @DisplayName("cancelling a shipped order is rejected") void shippedCannotCancel() {}
}
""",
        "Dockerfile": "FROM eclipse-temurin:17-jre\nEXPOSE 8080\nENTRYPOINT [\"java\",\"-jar\",\"/app.jar\"]\n",
    },
    "inventory-service": {
        "package.json": '{"name": "inventory-service", "dependencies": {"express": "^4.18.0", "kafkajs": "^2.2.0", "mongoose": "^8.0.0"}}',
        "src/server.js": """const express = require('express');
const stockRoutes = require('./routes/stock');
const app = express();
app.use('/api/stock', stockRoutes);
app.listen(process.env.PORT || 3000);
""",
        "src/routes/stock.js": """const express = require('express');
const router = express.Router();
router.get('/:sku', async (req, res) => res.json(await StockItem.findOne({ sku: req.params.sku })));
router.post('/reserve', async (req, res) => {
  if (req.body.quantity > 50) { throw new Error('Reservation quantity exceeds the per-order maximum'); }
  res.status(201).end();
});
module.exports = router;
""",
        "src/events/orderConsumer.js": """const { Kafka } = require('kafkajs');
const kafka = new Kafka({ clientId: 'inventory', brokers: [process.env.KAFKA_BROKERS] });
const consumer = kafka.consumer({ groupId: 'inventory-reservations' });
async function run() {
  await consumer.subscribe({ topic: 'order.created' });
  await consumer.run({ eachMessage: async ({ message }) => reserveStock(JSON.parse(message.value)) });
}
""",
        "src/models/stockItem.js": """const mongoose = require('mongoose');
const stockSchema = new mongoose.Schema({
  sku: { type: String, required: true },
  available: Number,
  reserved: Number,
});
module.exports = mongoose.model('StockItem', stockSchema);
""",
    },
    "payment-service": {
        "requirements.txt": "fastapi==0.110.0\nsqlalchemy==2.0.0\npika==1.3.2\nrequests==2.31.0\n",
        "app/main.py": """from fastapi import FastAPI, APIRouter
import requests
import pika

REFUND_APPROVAL_LIMIT = 500
PAYMENT_GATEWAY_URL = "https://pay.gatewayco.example.net/charges"

router = APIRouter(prefix="/api/refunds")
app = FastAPI()

@router.post("")
def create_refund(req: RefundRequest):
    if req.amount > REFUND_APPROVAL_LIMIT:
        refund.status = "PENDING_APPROVAL"
        raise ApprovalRequired("Refunds above the approval limit need supervisor approval")
    requests.post(PAYMENT_GATEWAY_URL, json={"amount": req.amount})
    channel.basic_publish(exchange='', routing_key='refund.completed', body=b'...')
    return refund

@router.get("/{refund_id}")
def get_refund(refund_id: str):
    return load(refund_id)
""",
        "app/models.py": """class Refund(Base):
    __tablename__ = 'refunds'
    id = Column(String, primary_key=True)
    order_id = Column(String, ForeignKey('orders.order_id'))
    amount = Column(Numeric)
    status = Column(String)
""",
        "app/events.py": """import json
import os

import boto3

sqs = boto3.client("sqs")
s3 = boto3.client("s3")
REFUND_EVENTS_QUEUE_URL = os.environ["REFUND_EVENTS_QUEUE_URL"]
RECEIPTS_BUCKET = os.getenv("RECEIPTS_BUCKET")


def publish_refund_completed(refund):
    sqs.send_message(QueueUrl=REFUND_EVENTS_QUEUE_URL, MessageBody=json.dumps({"refund_id": refund.id, "amount": refund.amount}))


def store_receipt(refund, pdf_bytes):
    s3.put_object(Bucket=RECEIPTS_BUCKET, Key="receipts/%s.pdf" % refund.id, Body=pdf_bytes)
""",
        "app/cleanup.py": """import os

import boto3

RECEIPT_RETENTION_DAYS = 365
s3 = boto3.client("s3")


def handler(event, context):
    bucket = os.environ["RECEIPTS_BUCKET"]
    for obj in s3.list_objects_v2(Bucket=bucket, Prefix="receipts/").get("Contents", []):
        if age_in_days(obj) > RECEIPT_RETENTION_DAYS:
            s3.delete_object(Bucket=bucket, Key=obj["Key"])
""",
    },
    "reporting-batch": {
        "requirements.txt": "pika==1.3.2\npsycopg2==2.9.9\nparamiko==3.4.0\n",
        "jobs/daily_sales.py": """import csv, paramiko, pika

def run():
    rows = db.execute("SELECT order_id, total, status FROM orders WHERE created_at >= now() - interval '1 day'")
    with open('/tmp/sales.csv', 'w') as fh:
        csv.writer(fh).writerows(rows)
    sftp = paramiko.SFTPClient.from_transport(transport)
    sftp.put('/tmp/sales.csv', '/inbound/sales.csv')

def on_refund(ch, method, props, body):
    pass

channel.basic_consume(queue='refund.completed', on_message_callback=on_refund)
""",
        "deploy/cronjob.yaml": """apiVersion: batch/v1
kind: CronJob
metadata:
  name: daily-sales-export
spec:
  schedule: "30 1 * * *"
  jobTemplate:
    spec:
      template:
        spec:
          containers:
            - name: export
              image: registry.local/reporting-batch:1.4.0
""",
        "config/settings.yaml": "database:\n  url: postgresql://reporter@orders-db:5432/orders\nsftp:\n  host: sftp.finance-partner.example.net\n",
        "lambdas/finance_sender.py": """import os

import boto3

s3 = boto3.client("s3")


def handler(event, context):
    for record in event["Records"]:
        bucket = record["s3"]["bucket"]["name"]
        key = record["s3"]["object"]["key"]
        s3.download_file(bucket, key, "/tmp/sales.parquet")
        send_to_finance("/tmp/sales.parquet", os.environ["SFTP_HOST"])
""",
    },
    "refund-notifier": {
        "requirements.txt": "boto3==1.34.0\n",
        "handler.py": """import json
import os

import boto3

sns = boto3.client("sns")
dynamodb = boto3.resource("dynamodb")
TOPIC_ARN = os.environ["REFUND_TOPIC_ARN"]
table = dynamodb.Table(os.environ["NOTIFY_TABLE"])


def lambda_handler(event, context):
    for record in event["Records"]:
        refund = json.loads(record["body"])
        if refund["amount"] <= 0:
            continue
        table.put_item(Item={"refund_id": refund["refund_id"], "status": "NOTIFIED"})
        sns.publish(TopicArn=TOPIC_ARN, Subject="Refund processed", Message=json.dumps(refund))
""",
        "callbacks.py": """import json
import os

import boto3

dynamodb = boto3.resource("dynamodb")
table = dynamodb.Table(os.environ["NOTIFY_TABLE"])


def handle_confirmation(event, context):
    body = json.loads(event["body"])
    table.update_item(Key={"refund_id": body["refund_id"]}, UpdateExpression="SET partner_status = :s",
                      ExpressionAttributeValues={":s": body["status"]})
    return {"statusCode": 204}
""",
    },
    "data-pipelines": {
        "requirements.txt": "apache-airflow-providers-amazon==8.16.0\napache-airflow-providers-postgres==5.10.0\n",
        "dags/daily_sales_export.py": """from datetime import datetime, timedelta

import boto3
from airflow import DAG
from airflow.datasets import Dataset
from airflow.operators.python import PythonOperator
from airflow.providers.amazon.aws.operators.glue import GlueJobOperator
from airflow.providers.amazon.aws.operators.lambda_function import LambdaInvokeFunctionOperator
from airflow.providers.postgres.hooks.postgres import PostgresHook
from airflow.sensors.external_task import ExternalTaskSensor

SALES_DATASET = Dataset("s3://larkspur-reports/sales/")
s3 = boto3.client("s3")
default_args = {"owner": "data-team", "retries": 2, "retry_delay": timedelta(minutes=10)}


def extract_sales(**context):
    hook = PostgresHook(postgres_conn_id="orders_db")
    rows = hook.get_records("SELECT order_id, total, status FROM orders WHERE created_at >= %(start)s")
    s3.put_object(Bucket="larkspur-reports", Key="raw/orders.csv", Body=to_csv(rows))


with DAG(
    dag_id="daily_sales_export",
    description="Builds the daily sales file for Finance",
    schedule="30 1 * * *",
    start_date=datetime(2024, 1, 1),
    catchup=False,
    default_args=default_args,
    tags=["finance", "sales"],
) as dag:
    wait_for_snapshot = ExternalTaskSensor(
        task_id="wait_for_orders_snapshot",
        external_dag_id="orders_snapshot",
        external_task_id="snapshot_orders",
    )
    extract = PythonOperator(task_id="extract_sales", python_callable=extract_sales)
    aggregate = GlueJobOperator(task_id="aggregate_sales", job_name="sales-aggregation", outlets=[SALES_DATASET])
    notify = LambdaInvokeFunctionOperator(task_id="send_to_finance", function_name="finance-file-sender")

    wait_for_snapshot >> extract >> aggregate >> notify
""",
        "dags/orders_snapshot.py": """import boto3
import pendulum
from airflow.decorators import dag, task

s3 = boto3.client("s3")


@dag(schedule="@daily", start_date=pendulum.datetime(2024, 1, 1), catchup=False, tags=["orders"])
def orders_snapshot():
    @task
    def snapshot_orders():
        return hook.copy_expert("COPY (SELECT * FROM orders) TO STDOUT", "/tmp/orders.csv")

    @task
    def publish_snapshot(path):
        s3.upload_file(path, "larkspur-reports", "snapshots/orders.csv")

    publish_snapshot(snapshot_orders())


orders_snapshot()
""",
        "dags/finance_reconciliation.py": """import pendulum
from airflow import DAG
from airflow.datasets import Dataset
from airflow.operators.bash import BashOperator
from airflow.operators.trigger_dagrun import TriggerDagRunOperator

with DAG("finance_reconciliation", schedule=[Dataset("s3://larkspur-reports/sales/")],
         start_date=pendulum.datetime(2024, 1, 1), catchup=False) as dag:
    reconcile = BashOperator(task_id="reconcile", bash_command="python -m recon.run --date {{ ds }}")
    archive = TriggerDagRunOperator(task_id="trigger_archive", trigger_dag_id="sales_archive")
    reconcile >> archive
""",
        "glue/sales_aggregation.py": """import sys

from awsglue.context import GlueContext
from pyspark.context import SparkContext

glue = GlueContext(SparkContext.getOrCreate())
spark = glue.spark_session
orders = spark.read.csv("s3://larkspur-reports/raw/orders.csv", header=True)
daily = orders.groupBy("status").sum("total")
daily.write.mode("overwrite").parquet("s3://larkspur-reports/sales/")
""",
    },
    "platform-infra": {
        "variables.tf": """variable "env" {
  description = "Deployment environment"
  default     = "dev"
}

variable "db_password" {
  sensitive = true
}
""",
        "terraform.tfvars": 'env = "prod"\n',
        "main.tf": """locals {
  prefix = "larkspur-${var.env}"
}
""",
        "messaging.tf": """resource "aws_sqs_queue" "refund_events" {
  name                       = "${local.prefix}-refund-events"
  visibility_timeout_seconds = 60
  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.refund_events_dlq.arn
    maxReceiveCount     = 5
  })
}

resource "aws_sqs_queue" "refund_events_dlq" {
  name = "${local.prefix}-refund-events-dlq"
}

resource "aws_sns_topic" "refunds" {
  name = "${local.prefix}-refunds"
}

resource "aws_sns_topic_subscription" "refunds_partner" {
  topic_arn = aws_sns_topic.refunds.arn
  protocol  = "https"
  endpoint  = "https://hooks.loyalty-partner.example.net/refunds"
}
""",
        "lambdas.tf": """data "archive_file" "refund_notifier" {
  type        = "zip"
  source_dir  = "${path.module}/../refund-notifier"
  output_path = "${path.module}/build/refund-notifier.zip"
}

resource "aws_lambda_function" "refund_notifier" {
  function_name = "${local.prefix}-refund-notifier"
  handler       = "handler.lambda_handler"
  runtime       = "python3.12"
  filename      = data.archive_file.refund_notifier.output_path
  timeout       = 30

  environment {
    variables = {
      REFUND_TOPIC_ARN = aws_sns_topic.refunds.arn
      NOTIFY_TABLE     = aws_dynamodb_table.refund_notifications.name
    }
  }
}

resource "aws_lambda_event_source_mapping" "refund_events" {
  event_source_arn = aws_sqs_queue.refund_events.arn
  function_name    = aws_lambda_function.refund_notifier.arn
  batch_size       = 10
}

resource "aws_lambda_function" "partner_callback" {
  function_name = "${local.prefix}-partner-callback"
  handler       = "callbacks.handle_confirmation"
  runtime       = "python3.12"
  filename      = data.archive_file.refund_notifier.output_path

  environment {
    variables = {
      NOTIFY_TABLE = aws_dynamodb_table.refund_notifications.name
    }
  }
}

module "finance_file_sender" {
  source        = "./modules/python-lambda"
  function_name = "finance-file-sender"
  handler       = "finance_sender.handler"
  source_dir    = "${path.module}/../reporting-batch/lambdas"
  environment = {
    SFTP_HOST = "sftp.finance-partner.example.net"
  }
}

resource "aws_s3_bucket_notification" "reports" {
  bucket = aws_s3_bucket.reports.id

  lambda_function {
    lambda_function_arn = module.finance_file_sender.arn
    events              = ["s3:ObjectCreated:*"]
    filter_prefix       = "sales/"
  }
}

resource "aws_lambda_function" "receipts_cleanup" {
  function_name = "${local.prefix}-receipts-cleanup"
  handler       = "app.cleanup.handler"
  runtime       = "python3.12"
  s3_bucket     = "larkspur-artifacts"
  s3_key        = "payment-service/cleanup.zip"

  environment {
    variables = {
      RECEIPTS_BUCKET = aws_s3_bucket.receipts.bucket
    }
  }
}

resource "aws_cloudwatch_event_rule" "nightly_cleanup" {
  name                = "${local.prefix}-nightly-receipts-cleanup"
  description         = "Deletes refund receipts older than the retention period"
  schedule_expression = "cron(0 3 * * ? *)"
}

resource "aws_cloudwatch_event_target" "nightly_cleanup" {
  rule = aws_cloudwatch_event_rule.nightly_cleanup.name
  arn  = aws_lambda_function.receipts_cleanup.arn
}
""",
        "modules/python-lambda/main.tf": """variable "function_name" {}
variable "handler" {}
variable "source_dir" {}
variable "environment" {
  default = {}
}

resource "aws_lambda_function" "this" {
  function_name = var.function_name
  handler       = var.handler
  runtime       = "python3.12"
  filename      = "${var.source_dir}.zip"

  environment {
    variables = var.environment
  }
}

output "arn" {
  value = aws_lambda_function.this.arn
}
""",
        "data.tf": """resource "aws_s3_bucket" "reports" {
  bucket = "larkspur-reports"
}

resource "aws_s3_bucket" "receipts" {
  bucket = "${local.prefix}-receipts"
}

resource "aws_dynamodb_table" "refund_notifications" {
  name         = "${local.prefix}-refund-notifications"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "refund_id"

  attribute {
    name = "refund_id"
    type = "S"
  }
}

resource "aws_db_instance" "orders" {
  identifier     = "orders-db"
  engine         = "postgres"
  instance_class = "db.t3.medium"
  db_name        = "orders"
  username       = "orders"
  password       = var.db_password
}

resource "aws_secretsmanager_secret" "payment_gateway" {
  name = "payment/gateway-api-key"
}
""",
        "compute.tf": """resource "aws_ecs_task_definition" "payment_service" {
  family = "payment-service"
  container_definitions = jsonencode([
    {
      name  = "payment-service"
      image = "123456789012.dkr.ecr.eu-west-1.amazonaws.com/payment-service:1.4.0"
      environment = [
        { name = "REFUND_EVENTS_QUEUE_URL", value = aws_sqs_queue.refund_events.url },
        { name = "RECEIPTS_BUCKET", value = aws_s3_bucket.receipts.bucket }
      ]
    }
  ])
}

resource "aws_ecs_service" "payment_service" {
  name            = "payment-service"
  task_definition = aws_ecs_task_definition.payment_service.arn
  desired_count   = 2
}

resource "aws_glue_job" "sales_aggregation" {
  name     = "sales-aggregation"
  role_arn = "arn:aws:iam::123456789012:role/glue"

  command {
    script_location = "s3://larkspur-artifacts/glue/sales_aggregation.py"
  }
}

resource "aws_mwaa_environment" "pipelines" {
  name               = "${local.prefix}-airflow"
  dag_s3_path        = "dags/"
  source_bucket_arn  = "arn:aws:s3:::larkspur-artifacts"
}
""",
        "api.tf": """resource "aws_apigatewayv2_api" "partner" {
  name          = "${local.prefix}-partner-api"
  protocol_type = "HTTP"
}

resource "aws_apigatewayv2_integration" "partner_callback" {
  api_id           = aws_apigatewayv2_api.partner.id
  integration_type = "AWS_PROXY"
  integration_uri  = aws_lambda_function.partner_callback.invoke_arn
}

resource "aws_apigatewayv2_route" "refund_confirmation" {
  api_id    = aws_apigatewayv2_api.partner.id
  route_key = "POST /partner/refund-confirmations"
  target    = "integrations/${aws_apigatewayv2_integration.partner_callback.id}"
}
""",
    },
}

SOP = """# Refund and Cancellation SOP

Owner: Customer Operations (ops-desk@larkspur.example). Version 3.2 (approved).

## 1. Purpose
This procedure describes how customer service clerks handle order cancellations and refunds.

## 2. Order cancellation
Clerks may cancel an order on request. Orders that are not paid within 48 hours are cancelled automatically by the system.
Shipped orders cannot be cancelled; the customer must request a return instead.

## 3. Refunds
Refunds above 1000 require approval by a supervisor before the payment is reversed.
After a refund completes, Finance receives the daily sales file by SFTP.

## 4. Fraud screening
Every order is screened by the Risk team before shipment.
"""

JIRA = """Issue key,Summary,Issue Type,Status,Epic Link,Labels,Labels,Description,Reporter
ORD-100,Order lifecycle,Epic,In Progress,,orders,,Epic for order capture and cancellation,a.person@larkspur.example
ORD-101,Cancel unpaid orders automatically,Story,Done,ORD-100,orders,automation,Orders not paid within the agreed window are cancelled,a.person@larkspur.example
ORD-102,Supervisor approval for large refunds,Story,Done,ORD-100,refunds,,Refunds above the approval limit need a supervisor (ask b.person@larkspur.example),a.person@larkspur.example
ORD-103,Fraud screening before shipment,Story,To Do,ORD-100,risk,,Integrate with risk engine,a.person@larkspur.example
"""


def docx_bytes(paragraphs):
    body = "".join(
        '<w:p>%s<w:r><w:t xml:space="preserve">%s</w:t></w:r></w:p>' % (
            ('<w:pPr><w:pStyle w:val="Heading%d"/></w:pPr>' % lvl) if lvl else "", text)
        for lvl, text in paragraphs)
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>%s</w:body></w:document>' % body)
    import io
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        z.writestr("word/document.xml", doc)
    return buf.getvalue()


FEATURE_ONLY = """from fastapi import APIRouter

router = APIRouter(prefix="/api/express-refunds")


@router.post("")
def express_refund_unmerged(req):
    req.status = "EXPRESS_PAID"
    return req
"""


def git(cwd, *args):
    subprocess.run(["git", "-C", cwd] + list(args), check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   env=dict(os.environ, GIT_AUTHOR_NAME="Fixture", GIT_AUTHOR_EMAIL="fixture@invalid", GIT_COMMITTER_NAME="Fixture",
                            GIT_COMMITTER_EMAIL="fixture@invalid"))


def main(target):
    repos = os.path.join(target, "repos")
    for repo, files in FILES.items():
        root = os.path.join(repos, repo)
        for rel, content in files.items():
            p = os.path.join(root, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(content)
        git(root, "init", "-q")
        git(root, "add", "-A")
        msg = {"order-service": "ORD-101 cancel unpaid orders job", "payment-service": "ORD-102 refund approval limit"}.get(repo, "initial import")
        git(root, "commit", "-q", "-m", msg)
        git(root, "branch", "-M", "master")
        if repo == "payment-service":
            # a developer's working copy on an unmerged feature branch: the knowledge base must describe master
            git(root, "checkout", "-q", "-b", "feature/express-refunds")
            with open(os.path.join(root, "app", "express.py"), "w", encoding="utf-8") as fh:
                fh.write(FEATURE_ONLY)
            git(root, "add", "-A")
            git(root, "commit", "-q", "-m", "ORD-150 express refunds (not merged)")
    docs = os.path.join(target, "docs")
    os.makedirs(docs, exist_ok=True)
    with open(os.path.join(docs, "refund-sop.md"), "w", encoding="utf-8") as fh:
        fh.write(SOP)
    with open(os.path.join(docs, "order-handling-guide.docx"), "wb") as fh:
        fh.write(docx_bytes([(1, "Order handling guide"), (2, "Placing an order"),
                             (0, "A clerk captures the customer number, product SKU and quantity. The quantity per order line is limited to 50 units."),
                             (2, "Express delivery"), (0, "Express delivery is available for all products.")]))
    with open(os.path.join(target, "jira.csv"), "w", encoding="utf-8") as fh:
        fh.write(JIRA)
    cfg = {
        "system_name": "Larkspur Order Management",
        "subtitle": "Functional knowledge base (fixture)",
        "repo_roots": [{"path": repos, "role": "adjacent", "roles": {"order-service": "core", "order-web": "core", "payment-service": "core",
                                                                     "platform-infra": "infrastructure"}}],
        "documents": [{"path": docs, "type": "sop", "authority": "approved"}],
        "jira": [{"path": os.path.join(target, "jira.csv")}],
        "depth": "standard",
        "analysis_branch": "master",
        "context_notes": ["The product owner's main concern is refunds above the approval limit."],
    }
    import json
    with open(os.path.join(target, "kb.config.json"), "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2)
    print(os.path.join(target, "kb.config.json"))


if __name__ == "__main__":
    main(os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "fixture"))
