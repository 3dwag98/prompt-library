#!/usr/bin/env python3
"""Write the kind of output the analyst swarm produces for the fixture
estate (see make_fixture.py) so that merge, validation and the HTML report
can be exercised without running agents. Evidence line numbers are computed
from anchor strings, exactly as analysts are asked to cite them.

Usage: python3 simulate_analysts.py <workspace> <fixture-dir>
"""

import json
import os
import sys


def main(ws, fx):
    repos = os.path.join(fx, "repos")

    def ev(repo, path, anchor, span=0):
        with open(os.path.join(repos, repo, path), encoding="utf-8") as fh:
            lines = fh.read().split("\n")
        for i, ln in enumerate(lines, 1):
            if anchor in ln:
                return {"type": "code", "repo": repo, "path": path, "lines": [i, i + span], "anchor": anchor}
        raise SystemExit("anchor not found: %s %s %s" % (repo, path, anchor))

    def cfg(repo, path, anchor, span=0):
        e = ev(repo, path, anchor, span)
        e["type"] = "config"
        return e

    def doc(docid, section, quote):
        return {"type": "doc", "doc": docid, "section": section, "quote": quote}

    OS = "src/main/java/com/larkspur/orders/service/OrderService.java"
    OC = "src/main/java/com/larkspur/orders/api/OrderController.java"
    out = {}
    out["census/census-order-service.json"] = {
        "phase": "census", "packet": "census-order-service", "summary": "Order service profile",
        "entities": {"systems": [{"key": "order-service", "name": "Order Service", "role": "core", "kind": "backend-service",
                                  "description": "Captures customer orders, checks stock, calculates tax, publishes order events and cancels unpaid orders.",
                                  "business_purpose": "System of record for customer orders and their lifecycle.", "status": "CONFIRMED",
                                  "evidence": [ev("order-service", OC, "@RequestMapping(\"/api/orders\")"), ev("order-service", OS, "public OrderDto create")]}]},
        "coverage": {"read": ["pom.xml", "src/main/java/**"], "notes": "lightweight profile"}}
    out["census/census-order-web.json"] = {
        "phase": "census", "packet": "census-order-web", "summary": "Order web profile",
        "entities": {"systems": [{"key": "order-web", "name": "Order Desk (web)", "role": "core", "kind": "frontend-web-app",
                                  "description": "Browser application used by clerks and supervisors to create, view and cancel orders and to request refunds.",
                                  "status": "CONFIRMED", "evidence": [ev("order-web", "src/App.tsx", "<Routes>", 5)]}]},
        "coverage": {"read": ["src/**"]}}
    out["code/code-order-service-001.json"] = {
        "phase": "code", "packet": "code-order-service-001", "summary": "Order service mined",
        "entities": {
            "apis": [
                {"key": "order-service POST /api/orders", "name": "Create order", "system": "order-service", "method": "POST", "path": "/api/orders",
                 "purpose": "Creates an order after checking stock with Inventory and fetching the tax rate.", "roles": ["CLERK"],
                 "request": {"fields": [{"name": "customerId", "required": True, "validation": "not blank - 'Customer number is required'"},
                                        {"name": "sku", "required": True}, {"name": "quantity", "required": True, "validation": "1..50"}]},
                 "status": "CONFIRMED", "evidence": [ev("order-service", OC, "@PostMapping", 2)],
                 "refs": {"rules": ["BR-order-quantity-range", "BR-stock-availability"], "integrations": []}},
                {"key": "order-service PUT /api/orders/{orderId}/cancel", "name": "Cancel order", "system": "order-service", "method": "PUT",
                 "path": "/api/orders/{orderId}/cancel", "purpose": "Cancels an order unless it has shipped.", "roles": ["SUPERVISOR"],
                 "status": "CONFIRMED", "evidence": [ev("order-service", OC, "@PutMapping", 2)], "refs": {"rules": ["BR-no-cancel-after-shipment"]}},
            ],
            "rules": [
                {"key": "BR-order-quantity-range", "name": "Order quantity range", "statement": "Each order must name a customer and a SKU and order between 1 and 50 units.",
                 "category": "validation", "parameters": [{"name": "min quantity", "value": "1"}, {"name": "max quantity", "value": "50"}],
                 "status": "CONFIRMED", "evidence": [ev("order-service", "src/main/java/com/larkspur/orders/api/CreateOrderRequest.java", "@Min(1) @Max(50)")],
                 "refs": {"apis": ["order-service POST /api/orders"]}},
                {"key": "BR-stock-availability", "name": "Stock must be available", "statement": "An order is rejected with 'Insufficient stock for the requested quantity' when available stock is lower than the ordered quantity.",
                 "category": "eligibility", "status": "CONFIRMED", "evidence": [ev("order-service", OS, "if (stock.getAvailable() < req.getQuantity())", 2)]},
                {"key": "BR-no-cancel-after-shipment", "name": "Shipped orders cannot be cancelled", "statement": "Cancelling an order in status SHIPPED is rejected with 'Shipped orders cannot be cancelled'.",
                 "category": "workflow", "status": "CONFIRMED", "evidence": [ev("order-service", OS, "if (order.getStatus() == OrderStatus.SHIPPED)", 2)]},
                {"key": "BR-auto-cancel-unpaid", "name": "Unpaid orders are cancelled automatically", "statement": "Every hour, orders still in status NEW and older than orders.unpaid-cancel-hours (24 in the default configuration) are set to CANCELLED.",
                 "category": "workflow", "parameters": [{"name": "orders.unpaid-cancel-hours", "value": "24", "source": "application.yml"}],
                 "status": "CONFIRMED", "evidence": [ev("order-service", OS, "@Scheduled(cron", 4), cfg("order-service", "src/main/resources/application.yml", "unpaid-cancel-hours")]},
            ],
            "state_machines": [
                {"key": "order-service OrderStatus", "name": "Order status", "entity": "Order", "field": "status",
                 "states": ["NEW", "RESERVED", "PAID", "SHIPPED", "CANCELLED"],
                 "transitions": [
                     {"from": "(start)", "to": "NEW", "trigger": "Order created (POST /api/orders)", "evidence": [ev("order-service", OS, "order.setStatus(OrderStatus.NEW)")]},
                     {"from": "NEW", "to": "CANCELLED", "trigger": "Hourly auto-cancel of unpaid orders", "evidence": [ev("order-service", OS, "stale.forEach")]},
                     {"from": "NEW", "to": "CANCELLED", "trigger": "Supervisor cancels order", "guard": "status is not SHIPPED", "evidence": [ev("order-service", OS, "order.setStatus(OrderStatus.CANCELLED)")]},
                     {"from": "RESERVED", "to": "PAID", "trigger": "Not found in provided code", "status": "UNRESOLVED"},
                 ],
                 "status": "CONFIRMED", "evidence": [ev("order-service", "src/main/java/com/larkspur/orders/domain/OrderStatus.java", "public enum OrderStatus")],
                 "open_question": "Which component moves orders to RESERVED, PAID and SHIPPED? No code in the provided repositories sets these states."},
            ],
            "entities": [
                {"key": "order-service orders", "name": "Order", "system": "order-service", "table": "orders", "business_meaning": "A customer order with its status and total.",
                 "status": "CONFIRMED", "evidence": [ev("order-service", "src/main/java/com/larkspur/orders/domain/Order.java", "@Table(name = \"orders\")")]},
            ],
            "jobs": [{"key": "order-service cancelUnpaidOrders", "name": "Auto-cancel unpaid orders", "system": "order-service", "schedule": "0 0 * * * *",
                      "schedule_human": "Every hour, on the hour", "does": "Cancels orders in status NEW older than the configured number of hours.",
                      "status": "CONFIRMED", "evidence": [ev("order-service", OS, "@Scheduled(cron", 4)], "refs": {"rules": ["BR-auto-cancel-unpaid"]}}],
            "glossary": [{"key": "sku", "name": "SKU", "definition": "Stock keeping unit - the product identifier entered on an order and used for stock checks.",
                          "code_identifiers": ["sku", "getSku"], "status": "CONFIRMED", "evidence": [ev("order-service", "src/main/java/com/larkspur/orders/api/CreateOrderRequest.java", "private String sku")]}],
            "anomalies": [{"key": "ANM-reserved-paid-unset", "description": "OrderStatus declares RESERVED, PAID and SHIPPED but no provided code assigns them.",
                           "evidence": [ev("order-service", "src/main/java/com/larkspur/orders/domain/OrderStatus.java", "public enum OrderStatus")]}],
        },
        "fact_verdicts": [{"fact": "x", "verdict": "confirmed"}],
        "coverage": {"read": ["**"], "skipped": [], "notes": "All files read."}}
    out["code/code-payment-service-001.json"] = {
        "phase": "code", "packet": "code-payment-service-001", "summary": "Payment service mined",
        "entities": {
            "apis": [{"key": "payment-service POST /api/refunds", "name": "Request refund", "system": "payment-service", "method": "POST", "path": "/api/refunds",
                      "purpose": "Creates a refund; refunds above the approval limit are held for supervisor approval, others are sent to the payment gateway.",
                      "status": "CONFIRMED", "evidence": [ev("payment-service", "app/main.py", "@router.post(\"\")", 8)]}],
            "rules": [{"key": "BR-refund-approval-limit", "name": "Refund approval limit", "statement": "Refunds with an amount above 500 are set to PENDING_APPROVAL and need supervisor approval; smaller refunds are paid out immediately.",
                       "category": "authorization", "parameters": [{"name": "REFUND_APPROVAL_LIMIT", "value": "500"}],
                       "status": "CONFIRMED", "evidence": [ev("payment-service", "app/main.py", "REFUND_APPROVAL_LIMIT = 500"), ev("payment-service", "app/main.py", "if req.amount > REFUND_APPROVAL_LIMIT", 2)]}],
            "integrations": [{"key": "payment-service->ext:pay.gatewayco.example.net:http:POST /charges", "name": "Payment gateway charge/refund", "from": "payment-service",
                              "to": "ext:pay.gatewayco.example.net", "kind": "http", "direction": "outbound", "trigger": "Refund at or below the approval limit",
                              "data_exchanged": ["refund amount"], "error_handling": "No retry or error handling in code; exceptions propagate to the caller.",
                              "status": "CONFIRMED", "evidence": [ev("payment-service", "app/main.py", "requests.post(PAYMENT_GATEWAY_URL")]}],
        },
        "coverage": {"read": ["**"]}}
    out["docs/docs-001.json"] = {
        "phase": "docs", "packet": "docs-001", "summary": "SOP and guide analysed",
        "entities": {
            "documents": [{"key": "DOC-002", "summary": "Customer Operations SOP for cancellations and refunds (v3.2, approved).", "topics": ["cancellation", "refunds", "fraud"]},
                          {"key": "DOC-001", "summary": "Clerk guide for placing orders and delivery options.", "topics": ["order capture"]}],
            "doc_claims": [
                {"key": "CLM-auto-cancel-48h", "doc": "DOC-002", "section": "s3", "statement": "Unpaid orders are cancelled automatically after 48 hours.",
                 "category": "rule", "status": "CONFLICT", "conflict": "Code cancels after orders.unpaid-cancel-hours = 24 (application.yml).",
                 "quote": "Orders that are not paid within 48 hours are cancelled automatically", "refs": {"rules": ["BR-auto-cancel-unpaid"]},
                 "evidence": [doc("DOC-002", "s3", "Orders that are not paid within 48 hours are cancelled automatically by the system.")]},
                {"key": "CLM-shipped-no-cancel", "doc": "DOC-002", "section": "s3", "statement": "Shipped orders cannot be cancelled.", "category": "rule",
                 "status": "CORROBORATED", "refs": {"rules": ["BR-no-cancel-after-shipment"]},
                 "evidence": [doc("DOC-002", "s3", "Shipped orders cannot be cancelled"), ev("order-service", OS, "if (order.getStatus() == OrderStatus.SHIPPED)")]},
                {"key": "CLM-refund-approval-1000", "doc": "DOC-002", "section": "s4", "statement": "Refunds above 1000 require supervisor approval.", "category": "rule",
                 "status": "CONFLICT", "conflict": "Code applies the approval limit at 500 (REFUND_APPROVAL_LIMIT).", "refs": {"rules": ["BR-refund-approval-limit"]},
                 "evidence": [doc("DOC-002", "s4", "Refunds above 1000 require approval by a supervisor")]},
                {"key": "CLM-fraud-screening", "doc": "DOC-002", "section": "s5", "statement": "Every order is screened by the Risk team before shipment.", "category": "process-step",
                 "status": "DOC_ONLY", "evidence": [doc("DOC-002", "s5", "Every order is screened by the Risk team before shipment.")]},
                {"key": "CLM-quantity-50", "doc": "DOC-001", "section": "s2", "statement": "Quantity per order line is limited to 50 units.", "category": "rule",
                 "status": "CORROBORATED", "refs": {"rules": ["BR-order-quantity-range"]},
                 "evidence": [doc("DOC-001", "s2", "The quantity per order line is limited to 50 units."), ev("order-service", "src/main/java/com/larkspur/orders/api/CreateOrderRequest.java", "@Min(1) @Max(50)")]},
                {"key": "CLM-express-all-products", "doc": "DOC-001", "section": "s3", "statement": "Express delivery is available for all products.", "category": "rule",
                 "status": "DOC_ONLY", "evidence": [doc("DOC-001", "s3", "Express delivery is available for all products.")]},
            ],
            "processes": [{"key": "PRC-fraud-screening", "name": "Fraud screening before shipment", "description": "Risk team screens every order before shipment (per SOP).",
                           "status": "DOC_ONLY", "evidence": [doc("DOC-002", "s5", "Every order is screened by the Risk team before shipment.")],
                           "refs": {"jira": ["ORD-103"]}}],
            "roles": [{"key": "CLERK", "name": "CLERK", "description": "Customer service clerk: captures orders, requests refunds (SOP section 1).", "status": "CORROBORATED",
                       "evidence": [doc("DOC-002", "s2", "customer service clerks handle order cancellations and refunds"), ev("order-service", OC, "@PreAuthorize(\"hasRole('CLERK')\")")]}],
        },
        "coverage": {"read": ["DOC-001", "DOC-002"]}}
    out["jira/jira-001.json"] = {
        "phase": "jira", "packet": "jira-001", "summary": "Jira analysed",
        "entities": {"jira": [{"key": "ORD-101", "capability": "CAP-order-management", "refs": {"rules": ["BR-auto-cancel-unpaid"]}},
                              {"key": "ORD-102", "capability": "CAP-refunds", "refs": {"rules": ["BR-refund-approval-limit"]}},
                              {"key": "ORD-103", "capability": "CAP-order-management", "note": "Open story - no code found; consistent with fraud screening being DOC_ONLY."}]},
        "coverage": {"read": ["ORD-100..ORD-103"]}}
    out["capability/capability-order-service.json"] = {
        "phase": "capability", "packet": "capability-order-service", "summary": "capabilities",
        "entities": {
            "capabilities": [
                {"key": "CAP-order-management", "name": "Order management", "level": 1, "description": "Capture, view and cancel customer orders, including automatic cancellation of unpaid orders.",
                 "systems": ["order-web", "order-service", "inventory-service"], "actors": ["CLERK", "SUPERVISOR"],
                 "features": [{"name": "Create order", "refs": {"screens": ["order-web /orders/new"], "apis": ["order-service POST /api/orders"]}},
                              {"name": "Cancel order", "refs": {"apis": ["order-service PUT /api/orders/{orderId}/cancel"]}},
                              {"name": "Auto-cancel unpaid orders", "refs": {"jobs": ["order-service cancelUnpaidOrders"]}}],
                 "status": "CONFIRMED", "evidence": [ev("order-service", OC, "@RequestMapping(\"/api/orders\")")],
                 "refs": {"processes": ["PRC-place-order", "PRC-cancel-order"], "screens": ["order-web /orders/new", "order-web /orders/:orderId", "order-web /orders"]}},
                {"key": "CAP-refunds", "name": "Refunds", "level": 1, "description": "Request refunds; large refunds require supervisor approval; payouts go to the external payment gateway.",
                 "systems": ["order-web", "payment-service", "reporting-batch"], "actors": ["CLERK", "SUPERVISOR"],
                 "status": "CONFIRMED", "evidence": [ev("payment-service", "app/main.py", "@router.post(\"\")")],
                 "refs": {"processes": ["PRC-request-refund"], "screens": ["order-web /admin/refunds"]}},
                {"key": "CAP-finance-reporting", "name": "Finance reporting", "level": 1, "description": "Daily sales extract delivered to the finance partner by SFTP.",
                 "systems": ["reporting-batch"], "status": "CONFIRMED", "evidence": [ev("reporting-batch", "jobs/daily_sales.py", "sftp.put(")]},
            ],
            "processes": [
                {"key": "PRC-place-order", "name": "Place an order", "trigger": "Clerk submits the Create order screen", "systems": ["order-web", "api-gateway", "order-service", "inventory-service"], "status": "INFERRED", "reasoning": "Proposed from screen and API facts.",
                 "evidence": [ev("order-web", "src/api/client.ts", "createOrder")]},
                {"key": "PRC-cancel-order", "name": "Cancel an order", "trigger": "Supervisor cancels / hourly job", "systems": ["order-web", "order-service"], "status": "INFERRED", "reasoning": "Proposed from API and job facts.",
                 "evidence": [ev("order-service", OC, "@PutMapping")]},
                {"key": "PRC-request-refund", "name": "Request a refund", "trigger": "Clerk submits a refund", "systems": ["order-web", "payment-service", "reporting-batch"], "status": "INFERRED", "reasoning": "Proposed from refund API.",
                 "evidence": [ev("order-web", "src/api/client.ts", "requestRefund")]},
            ],
            "roles": [{"key": "SUPERVISOR", "name": "SUPERVISOR", "description": "Supervisor: can cancel orders and view the order list.", "status": "CONFIRMED",
                       "evidence": [ev("order-service", OC, "@PreAuthorize(\"hasRole('SUPERVISOR')\")")]}],
        },
        "coverage": {"read": ["kb.json"]}}
    WEB = "src/api/client.ts"
    out["process/process-prc-place-order.json"] = {
        "phase": "process", "packet": "process-prc-place-order", "summary": "Place order traced",
        "entities": {"processes": [{
            "key": "PRC-place-order", "name": "Place an order", "description": "A clerk captures an order on the Create order screen; the order service validates it, checks stock in Inventory, fetches the tax rate from the external tax provider, stores the order as NEW and publishes an order.created event that Inventory consumes.",
            "trigger": "Clerk clicks 'Place order' on the Create order screen", "actors": ["CLERK"], "systems": ["order-web", "api-gateway", "order-service", "inventory-service", "ext:api.taxcalc.example.net"],
            "outcome": "Order stored with status NEW; order.created event published.", "status": "CONFIRMED",
            "steps": [
                {"n": 1, "actor": "CLERK", "system": "order-web", "action": "Enters customer number, SKU, quantity and delivery option and clicks 'Place order'", "screen": "order-web /orders/new",
                 "evidence": [ev("order-web", "src/pages/NewOrder.tsx", "<button type=\"submit\"")], "status": "CONFIRMED"},
                {"n": 2, "system": "order-web", "action": "Sends POST /api/orders through the API gateway", "api": "order-service POST /api/orders",
                 "evidence": [ev("order-web", WEB, "createOrder"), cfg("api-gateway", "src/main/resources/application.yml", "Path=/api/orders/**")], "status": "CONFIRMED"},
                {"n": 3, "system": "order-service", "action": "Validates the request (customer and SKU required, quantity 1-50)", "rule": "BR-order-quantity-range",
                 "evidence": [ev("order-service", "src/main/java/com/larkspur/orders/api/CreateOrderRequest.java", "@NotBlank(message")], "status": "CONFIRMED"},
                {"n": 4, "system": "order-service", "action": "Requests current stock for the SKU from Inventory (GET /api/stock/{sku})", "integration": "order-service->inventory-service:http:GET /api/stock/{}",
                 "evidence": [ev("order-service", OS, "inventory.getStock"), ev("inventory-service", "src/routes/stock.js", "router.get('/:sku'")], "status": "CONFIRMED",
                 "decision": "Available stock lower than quantity?", "branches": [{"condition": "yes", "outcome": "Order rejected: 'Insufficient stock for the requested quantity'"}]},
                {"n": 5, "system": "order-service", "action": "Fetches the tax rate for the region from the external tax provider", "integration": "order-service->ext:api.taxcalc.example.net:http:GET /v2/rates/{}",
                 "evidence": [ev("order-service", OS, "restTemplate.getForObject")], "status": "CONFIRMED"},
                {"n": 6, "system": "order-service", "action": "Stores the order with status NEW", "entity": "order-service orders",
                 "evidence": [ev("order-service", OS, "order.setStatus(OrderStatus.NEW)", 1)], "status": "CONFIRMED"},
                {"n": 7, "system": "order-service", "action": "Publishes order.created to Kafka", "integration": "order-service->inventory-service:message:order.created",
                 "evidence": [ev("order-service", OS, "kafkaTemplate.send")], "status": "CONFIRMED"},
                {"n": 8, "system": "inventory-service", "action": "Consumes order.created and reserves stock", "evidence": [ev("inventory-service", "src/events/orderConsumer.js", "consumer.subscribe")],
                 "status": "INFERRED"},
            ],
            "exceptions": [{"condition": "Insufficient stock", "handling": "BusinessException returned to the caller; nothing stored.", "evidence": [ev("order-service", OS, "Insufficient stock")]},
                           {"condition": "Tax provider unavailable", "handling": "Not handled in code - the exception propagates and the order is not created.", "status": "INFERRED"}],
            "state_changes": [{"entity": "Order", "from": "(none)", "to": "NEW"}],
            "evidence": [ev("order-service", OS, "public OrderDto create")],
            "refs": {"capabilities": ["CAP-order-management"], "rules": ["BR-order-quantity-range", "BR-stock-availability"], "screens": ["order-web /orders/new"],
                     "apis": ["order-service POST /api/orders"], "jira": []},
        }]},
        "coverage": {"read": ["order-web", "api-gateway", "order-service", "inventory-service"]}}
    out["process/process-prc-request-refund.json"] = {
        "phase": "process", "packet": "process-prc-request-refund", "summary": "Refund traced",
        "entities": {"processes": [{
            "key": "PRC-request-refund", "name": "Request a refund", "description": "A clerk submits a refund; payment-service applies the approval limit, pays out via the external payment gateway, and announces completion to the reporting batch.",
            "trigger": "Clerk clicks 'Submit refund' on the Refund requests screen", "actors": ["CLERK", "SUPERVISOR"],
            "systems": ["order-web", "api-gateway", "payment-service", "ext:pay.gatewayco.example.net", "reporting-batch"],
            "outcome": "Refund paid (or held for approval) and refund.completed published.", "status": "CONFIRMED",
            "steps": [
                {"n": 1, "actor": "CLERK", "system": "order-web", "action": "Enters refund amount and reason and submits", "screen": "order-web /admin/refunds",
                 "evidence": [ev("order-web", "src/pages/RefundQueue.tsx", "Submit refund")], "status": "CONFIRMED"},
                {"n": 2, "system": "order-web", "action": "POST /api/refunds through the gateway", "api": "payment-service POST /api/refunds",
                 "evidence": [ev("order-web", WEB, "requestRefund"), cfg("api-gateway", "src/main/resources/application.yml", "Path=/api/refunds/**")], "status": "CONFIRMED"},
                {"n": 3, "system": "payment-service", "action": "If the amount is above 500 the refund is set to PENDING_APPROVAL and the request ends", "rule": "BR-refund-approval-limit",
                 "decision": "Amount > 500?", "evidence": [ev("payment-service", "app/main.py", "if req.amount > REFUND_APPROVAL_LIMIT", 2)], "status": "CONFIRMED"},
                {"n": 4, "system": "payment-service", "action": "Sends the refund to the payment gateway", "evidence": [ev("payment-service", "app/main.py", "requests.post(PAYMENT_GATEWAY_URL")], "status": "CONFIRMED"},
                {"n": 5, "system": "payment-service", "action": "Publishes refund.completed to RabbitMQ", "evidence": [ev("payment-service", "app/main.py", "basic_publish")], "status": "CONFIRMED"},
                {"n": 6, "system": "reporting-batch", "action": "Consumes refund.completed (handler body is empty)", "evidence": [ev("reporting-batch", "jobs/daily_sales.py", "basic_consume")], "status": "CONFIRMED"},
                {"n": 7, "actor": "SUPERVISOR", "action": "Approves refunds held in PENDING_APPROVAL", "status": "UNRESOLVED", "note": "No approval endpoint or screen found in the provided code."},
            ],
            "evidence": [ev("payment-service", "app/main.py", "def create_refund")],
            "open_question": "How are PENDING_APPROVAL refunds approved? No approval endpoint, screen or job exists in the provided code.",
            "refs": {"capabilities": ["CAP-refunds"], "rules": ["BR-refund-approval-limit"], "jira": ["ORD-102"]},
        }]},
        "coverage": {"read": ["order-web", "payment-service", "reporting-batch"]}}
    out["verify/verify-001.json"] = {
        "phase": "verify", "packet": "verify-001", "summary": "verification",
        "verdicts": [{"id": "PRC-place-order", "collection": "processes", "verdict": "verified", "notes": "Steps 1-7 match code order."},
                     {"id": "BR-refund-approval-limit", "collection": "rules", "verdict": "verified", "notes": "Limit 500 confirmed."}],
        "entities": {}, "coverage": {"read": ["2 entities"]}}
    out["narrative/narrative-executive.json"] = {
        "phase": "narrative", "packet": "narrative-executive", "summary": "narrative",
        "narrative": {"executive_summary": "Larkspur Order Management lets customer-service clerks capture and cancel orders and request refunds through the Order Desk web application. "
                                           "Orders are owned by the Order Service, which checks stock with the Inventory Service and obtains tax rates from an external provider. "
                                           "Refunds are handled by the Payment Service, which pays out through an external payment gateway; a nightly batch sends sales data to a finance partner by SFTP. "
                                           "Two documented rules differ from the code (auto-cancel window and refund approval limit) and fraud screening described in the SOP was not found in code.",
                      "highlights": ["6 repositories analysed; 3 external systems identified from code.", "2 conflicts between the SOP and the code need a decision.",
                                     "Order states RESERVED, PAID and SHIPPED are never set by the provided code."]},
        "coverage": {"read": ["kb.json"]}}
    PM, PE, NH = "app/main.py", "app/events.py", "handler.py"
    out["lifecycle/lifecycle-payment-service.json"] = {
        "phase": "lifecycle", "packet": "lifecycle-payment-service", "summary": "Refund lifecycle and notification audited",
        "entities": {
            "state_machines": [
                {"key": "payment-service Refund.status", "name": "Refund lifecycle", "kind": "explicit", "system": "payment-service",
                 "entity": "payment-service refunds", "field": "status",
                 "carriers": [{"store": "refunds.status", "kind": "column", "writers": ["app/main.py:13"]}],
                 "states": [{"name": "REQUESTED", "initial": True}, {"name": "PENDING_APPROVAL", "max_dwell": "not enforced"}, {"name": "PAID", "terminal": True}],
                 "transitions": [
                     {"from": "REQUESTED", "to": "PENDING_APPROVAL", "trigger": "POST /api/refunds with an amount above 500", "guard": "amount > REFUND_APPROVAL_LIMIT",
                      "guard_enforcement": "code-check", "status": "CONFIRMED", "evidence": [ev("payment-service", PM, "if req.amount > REFUND_APPROVAL_LIMIT", 1)]},
                     {"from": "REQUESTED", "to": "PAID", "trigger": "POST /api/refunds at or below 500; gateway called, refund.completed published",
                      "status": "INFERRED", "reasoning": "The gateway call and the event follow the guard; no explicit PAID write is visible.",
                      "evidence": [ev("payment-service", PM, "requests.post(PAYMENT_GATEWAY_URL", 1)]},
                     {"from": "PENDING_APPROVAL", "to": "PAID", "trigger": "Not found in provided code", "status": "UNRESOLVED"},
                 ],
                 "invariants": ["A refund is paid out at most once.", "A refund above the approval limit is never paid without approval."],
                 "testing": "No test covers either side of the approval limit.",
                 "observability": "SELECT status, count(*) FROM refunds GROUP BY status;",
                 "debugging": "A refund stuck in PENDING_APPROVAL: no code moves it on; check how approvals are handled outside these systems.",
                 "change_guide": "Adding a state: update create_refund, the Refund requests screen, the refund.completed consumers (reporting-batch, refund-notifier).",
                 "status": "CONFIRMED", "evidence": [ev("payment-service", PM, "refund.status = \"PENDING_APPROVAL\"")]},
                {"key": "estate refund notification", "name": "Refund notification across systems", "kind": "distributed",
                 "parts": [{"system": "payment-service", "role": "owner", "machine": "payment-service Refund.status"},
                           {"system": "refund-notifier", "role": "projection", "note": "records NOTIFIED per refund in DynamoDB"},
                           {"system": "ext:hooks.loyalty-partner.example.net", "role": "external", "note": "partner confirms through the callback API"}],
                 "states": [{"name": "PUBLISHED", "initial": True}, {"name": "NOTIFIED"}, {"name": "PARTNER_CONFIRMED", "terminal": True}],
                 "transitions": [
                     {"from": "PUBLISHED", "to": "NOTIFIED", "trigger": "refund-notifier consumes the refund event from SQS", "status": "CONFIRMED",
                      "evidence": [ev("refund-notifier", NH, "table.put_item(")]},
                     {"from": "NOTIFIED", "to": "PARTNER_CONFIRMED", "trigger": "Partner callback through the partner API", "status": "CONFIRMED",
                      "evidence": [ev("refund-notifier", "callbacks.py", "table.update_item(")]},
                 ],
                 "invariants": ["The partner is told about each refund once."],
                 "status": "INFERRED", "reasoning": "Joined from the SQS wiring in Terraform and the two handlers.",
                 "evidence": [ev("refund-notifier", NH, "def lambda_handler"), cfg("platform-infra", "messaging.tf", "resource \"aws_sqs_queue\" \"refund_events\"")]},
            ],
            "findings": [
                {"key": "FND-refund-approval-no-exit", "name": "Refunds above the limit can wait for ever", "label": "confirmed", "class": "stuck_state", "impact": "money",
                 "lifecycle": "payment-service Refund.status", "system": "payment-service",
                 "statement": "No endpoint, job or screen moves a refund out of PENDING_APPROVAL, so refunds above 500 are never paid.",
                 "sequence": [
                     {"step": "Clerk requests a refund of 800", "at": "payment-service/app/main.py", "evidence": [ev("payment-service", PM, "def create_refund")]},
                     {"step": "Status set to PENDING_APPROVAL and the request ends with ApprovalRequired", "at": "payment-service/app/main.py",
                      "evidence": [ev("payment-service", PM, "refund.status = \"PENDING_APPROVAL\"", 1)]},
                     {"step": "No writer moves PENDING_APPROVAL on in the provided code", "at": "payment-service (search: PENDING_APPROVAL)",
                      "evidence": [ev("payment-service", PM, "@router.get(\"/{refund_id}\")", 2)]}],
                 "fix": "Add an approval endpoint that moves PENDING_APPROVAL to APPROVED with a conditional update on status, then pays out.",
                 "regression_test": "Create a refund of 800, approve it, assert it is paid exactly once.",
                 "detect_in_prod": "SELECT count(*) FROM refunds WHERE status = 'PENDING_APPROVAL';",
                 "status": "CONFIRMED", "evidence": [ev("payment-service", PM, "refund.status = \"PENDING_APPROVAL\"")]},
                {"key": "FND-refund-duplicate-partner-notice", "name": "The partner can be told about a refund twice", "label": "likely", "class": "double_apply",
                 "impact": "user-visible", "lifecycle": "estate refund notification", "system": "refund-notifier",
                 "statement": "The notifier writes NOTIFIED and publishes to SNS without checking whether the refund was already notified; SQS redelivers a message "
                              "whose processing exceeded the 60-second visibility timeout or failed after publishing.",
                 "sequence": [
                     {"step": "SQS delivers the refund event (visibility timeout 60 s, up to 5 receives)", "at": "platform-infra/messaging.tf",
                      "evidence": [cfg("platform-infra", "messaging.tf", "visibility_timeout_seconds", 4)]},
                     {"step": "Handler writes NOTIFIED unconditionally", "at": "refund-notifier/handler.py", "evidence": [ev("refund-notifier", NH, "table.put_item(")]},
                     {"step": "Handler publishes to the refunds topic; the partner subscription receives it", "at": "refund-notifier/handler.py",
                      "evidence": [ev("refund-notifier", NH, "sns.publish(")]}],
                 "unverified_step": "Whether the partner de-duplicates by refund_id is outside the provided code.",
                 "fix": "Make the put_item conditional on attribute_not_exists(refund_id) and publish only when it succeeds.",
                 "regression_test": "Invoke the handler twice with the same record; assert one SNS publish.",
                 "detect_in_prod": "Count SNS publishes per refund_id in the notifier logs over a day; any count above 1 is a duplicate.",
                 "status": "INFERRED", "reasoning": "At-least-once delivery plus an unconditional side effect.",
                 "evidence": [ev("refund-notifier", NH, "sns.publish(")]},
                {"key": "FND-refund-status-literals", "name": "Refund states are string literals", "label": "smell", "class": "drifted_copies", "impact": "ops-only",
                 "system": "payment-service", "statement": "Refund states are plain strings in create_refund; there is no enum to keep writers and readers in step.",
                 "fix": "Introduce a RefundStatus enum.", "status": "CONFIRMED", "evidence": [ev("payment-service", PM, "refund.status = \"PENDING_APPROVAL\"")]},
            ],
            "questions": [{"key": "Q-refund-approval-owner", "question": "Who approves refunds above 500, and where?", "priority": "high",
                           "why": "No approval path in code.", "about": ["FND-refund-approval-no-exit"]}],
        },
        "coverage": {"read": ["payment-service/app/**", "refund-notifier/**", "platform-infra/messaging.tf"], "skipped": [], "notes": ""}}
    out["context/context-map.json"] = {
        "phase": "context", "packet": "context-map", "summary": "Context map proposed",
        "entities": {
            "contexts": [
                {"key": "CTX-order-management", "name": "Order management", "description": "Takes customer orders, keeps them consistent with stock and cancels the ones that stall.",
                 "systems": ["order-web", "api-gateway", "order-service"], "capabilities": ["CAP-order-management"], "owned_data": ["ENT-order-service-orders", "ENT-order-service-order-line"],
                 "language": ["order", "unpaid order", "SKU"],
                 "relations": [{"to": "CTX-inventory", "pattern": "customer-supplier", "direction": "upstream-of", "coupling": "event",
                                "via": ["INT-order-service-inventory-service-message-order-created"], "notes": "Inventory reserves stock on order.created."},
                               {"to": "CTX-inventory", "pattern": "customer-supplier", "direction": "downstream-of", "coupling": "api",
                                "via": ["INT-order-service-inventory-service-http-get-api-stock-param"], "notes": "Stock check at order time."},
                               {"to": "CTX-finance-reporting", "pattern": "shared-kernel", "direction": "upstream-of", "coupling": "data",
                                "via": ["INT-order-service-reporting-batch-database-orders", "INT-order-service-data-pipelines-database-orders"],
                                "notes": "Reporting reads the orders table directly."}],
                 "status": "CONFIRMED", "evidence": [ev("order-service", OC, "@RequestMapping(\"/api/orders\")")]},
                {"key": "CTX-inventory", "name": "Inventory", "description": "Knows the stock per SKU and reserves it for orders.", "systems": ["inventory-service"],
                 "owned_data": ["ENT-inventory-service-stockitem"], "status": "CONFIRMED", "evidence": [ev("inventory-service", "src/routes/stock.js", "router.get('/:sku'")]},
                {"key": "CTX-payments", "name": "Payments and refunds", "description": "Pays out refunds through the gateway and tells partners about them.",
                 "systems": ["payment-service", "refund-notifier"], "capabilities": ["CAP-refunds"], "owned_data": ["ENT-payment-service-refunds"],
                 "relations": [{"to": "CTX-order-management", "pattern": "conformist", "direction": "downstream-of", "coupling": "data",
                                "notes": "refunds.order_id references orders.order_id."},
                               {"to": "CTX-finance-reporting", "pattern": "published-language", "direction": "upstream-of", "coupling": "event",
                                "via": ["INT-payment-service-reporting-batch-message-refund-completed"]}],
                 "status": "CONFIRMED", "evidence": [ev("payment-service", "app/models.py", "__tablename__ = 'refunds'")]},
                {"key": "CTX-finance-reporting", "name": "Finance reporting", "description": "Extracts daily sales and reconciles them for the finance partner.",
                 "systems": ["reporting-batch", "data-pipelines"], "capabilities": ["CAP-finance-reporting"],
                 "relations": [{"to": "CTX-order-management", "pattern": "conformist", "direction": "downstream-of", "coupling": "workflow",
                                "via": ["INT-data-pipelines-reporting-batch-invoke-finance-fil-a8a74e"], "notes": "Pipelines invoke the finance file sender."}],
                 "status": "CONFIRMED", "evidence": [ev("reporting-batch", "jobs/daily_sales.py", "SELECT order_id, total, status FROM orders")]},
                {"key": "CTX-platform", "name": "Platform", "description": "Shared AWS infrastructure defined in Terraform.", "systems": ["platform-infra"],
                 "status": "CONFIRMED", "evidence": [cfg("platform-infra", "messaging.tf", "resource \"aws_sqs_queue\" \"refund_events\"")]},
            ],
            "findings": [
                {"key": "FND-orders-table-read-by-reporting", "name": "Reporting depends on the orders table layout", "label": "likely", "class": "drifted_copies",
                 "impact": "data-integrity", "system": "reporting-batch",
                 "statement": "reporting-batch and data-pipelines query order-service's orders table directly; a column change in order-service breaks both without a contract.",
                 "sequence": [{"step": "order-service owns the orders table", "evidence": [ev("order-service", "src/main/java/com/larkspur/orders/domain/Order.java", "@Table(name = \"orders\")")]},
                              {"step": "reporting-batch selects order_id, total, status from it", "evidence": [ev("reporting-batch", "jobs/daily_sales.py", "SELECT order_id, total, status FROM orders")]},
                              {"step": "data-pipelines copies the whole table nightly", "evidence": [ev("data-pipelines", "dags/orders_snapshot.py", "COPY (SELECT * FROM orders)")]}],
                 "unverified_step": "Whether a database view or replica isolates the readers is not visible in code.",
                 "fix": "Publish a reporting view (or export) owned by order-service and point both readers at it.",
                 "regression_test": "Schema test in order-service that the reporting view keeps its columns.",
                 "detect_in_prod": "Failed runs of the daily sales export after an order-service release.",
                 "status": "INFERRED", "reasoning": "Two readers outside the owning service, no contract found.",
                 "evidence": [ev("reporting-batch", "jobs/daily_sales.py", "SELECT order_id, total, status FROM orders")]},
            ],
            "decisions": [
                {"key": "ADR-event-driven-stock", "name": "Stock is reserved asynchronously from order events",
                 "decision": "order-service publishes order.created; inventory-service reserves stock when it consumes it.",
                 "context": "Keeps order capture available when inventory is slow.", "consequences": "An order can be accepted for stock that is gone between the check and the reservation.",
                 "systems": ["order-service", "inventory-service"], "alternatives": "A synchronous stock check also runs at order time.",
                 "status": "CONFIRMED", "evidence": [ev("order-service", OS, "kafkaTemplate.send"), ev("inventory-service", "src/events/orderConsumer.js", "consumer.subscribe")]},
                {"key": "ADR-refund-events-via-sqs", "name": "Refund events reach partners through SQS, Lambda and SNS",
                 "decision": "payment-service sends refund events to an SQS queue; a Lambda notifies the partner through an SNS topic.",
                 "consequences": "Delivery is at least once; consumers must be idempotent (see FND-refund-duplicate-partner-notice).",
                 "systems": ["payment-service", "refund-notifier", "platform-infra"], "status": "CONFIRMED",
                 "evidence": [ev("payment-service", PE, "sqs.send_message"), cfg("platform-infra", "messaging.tf", "resource \"aws_sqs_queue\" \"refund_events\"")]},
            ],
        },
        "coverage": {"read": ["kb.json", "integrations", "resources"]}}
    out["context/guide-payment-service.json"] = {
        "phase": "context", "packet": "guide-payment-service", "summary": "Engineering guide for payment-service",
        "entities": {"systems": [{
            "key": "payment-service", "name": "Payment Service",
            "conventions": ["FastAPI routers in app/main.py call the gateway client directly; there is no service layer.",
                            "Configuration comes from environment variables read at import time (app/events.py)."],
            "change_guide": ["New refund rule: change create_refund in app/main.py and add a test for both sides of the limit.",
                             "Changing the refund event payload: update reporting-batch and refund-notifier consumers in the same release."],
            "extension_points": ["New events: add a publisher in app/events.py and a queue in platform-infra messaging.tf."],
            "testing": ["No tests in the repository."],
            "operations": [{"symptom": "Refunds above 500 never paid", "checks": ["SELECT status, count(*) FROM refunds GROUP BY status"],
                            "likely_causes": ["No approval path (FND-refund-approval-no-exit)"], "action": "Escalate to the refunds owner."}],
            "status": "CONFIRMED", "evidence": [ev("payment-service", PE, "def publish_refund_completed")]}]},
        "coverage": {"read": ["payment-service/**"]}}
    for rel, data in out.items():
        p = os.path.join(ws, "raw", rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=1)
    print("wrote %d simulated analyst outputs" % len(out))


def topic(ws, fx, slug):
    """A topic analyst's output for the order-service slice of the 'order cancellation' topic."""
    repos = os.path.join(fx, "repos")

    def ev(repo, path, anchor, span=0):
        with open(os.path.join(repos, repo, path), encoding="utf-8") as fh:
            lines = fh.read().split("\n")
        for i, ln in enumerate(lines, 1):
            if anchor in ln:
                return {"type": "code", "repo": repo, "path": path, "lines": [i, i + span], "anchor": anchor}
        raise SystemExit("anchor not found: %s %s %s" % (repo, path, anchor))
    OS = "src/main/java/com/larkspur/orders/service/OrderService.java"
    OC = "src/main/java/com/larkspur/orders/api/OrderController.java"
    OR = "src/main/java/com/larkspur/orders/repo/OrderRepository.java"
    with open(os.path.join(ws, "state.json"), encoding="utf-8") as fh:
        st = json.load(fh)
    pids = sorted(k for k in (st.get("phases", {}).get("topic", {}) or {}).get("packets", {}) if k.startswith("topic-%s-order-service" % slug))
    if not pids:
        raise SystemExit("no topic packet for order-service")
    data = {
        "phase": "topic", "packet": pids[0], "topic": slug,
        "summary": "Two triggers cancel an order in order-service: a supervisor's PUT and the hourly auto-cancel of unpaid orders.",
        "walkthrough": [
            {"name": "Supervisor cancels an order", "trigger": "PUT /api/orders/{orderId}/cancel", "system": "order-service", "status": "CONFIRMED",
             "steps": [
                 {"action": "Receives the cancel request and passes the order id on", "layer": "api", "system": "order-service",
                  "function": "OrderController.cancel", "status": "CONFIRMED", "evidence": [ev("order-service", OC, "public OrderDto cancel")]},
                 {"action": "Rejects the cancel when the order is already shipped", "layer": "rule", "system": "order-service",
                  "function": "OrderService.cancel", "data": [{"table": "orders", "columns": ["status"], "op": "read"}],
                  "status": "CONFIRMED", "evidence": [ev("order-service", OS, "OrderStatus.SHIPPED", 2)]},
                 {"action": "Sets the order status to CANCELLED", "layer": "data", "system": "order-service", "function": "OrderService.cancel",
                  "data": [{"table": "orders", "columns": ["status"], "op": "write"}], "status": "CONFIRMED",
                  "evidence": [ev("order-service", OS, "order.setStatus(OrderStatus.CANCELLED)")]},
                 {"action": "Tells inventory to release the reserved stock", "layer": "message", "system": "order-service",
                  "status": "UNRESOLVED", "note": "No event or call after the status change was found.",
                  "question": "Does anything release reserved stock when an order is cancelled?"}]},
            {"name": "Hourly auto-cancel of unpaid orders", "trigger": "Scheduled job (every hour)", "system": "order-service", "status": "CONFIRMED",
             "steps": [
                 {"action": "Selects orders still NEW after the configured number of hours", "layer": "data", "system": "order-service",
                  "function": "OrderRepository.findUnpaidOlderThanHours",
                  "data": [{"table": "orders", "columns": ["status", "created_at"], "op": "filter"}], "status": "CONFIRMED",
                  "evidence": [ev("order-service", OR, "@Query", 1)]},
                 {"action": "Sets each of them to CANCELLED", "layer": "data", "system": "order-service", "function": "OrderService.cancelUnpaidOrders",
                  "data": [{"table": "orders", "columns": ["status"], "op": "write"}], "status": "CONFIRMED",
                  "evidence": [ev("order-service", OS, "stale.forEach")]}]}],
        "impact": [
            {"change": "Add a new order status", "affected": "reporting-batch daily sales job",
             "why": "It reads orders by status; a new value is not counted.", "evidence": [ev("reporting-batch", "jobs/daily_sales.py", "orders")]},
            {"change": "Change the unpaid-order window", "affected": "Auto-cancel of unpaid orders",
             "why": "The window comes from configuration and is used by the query that selects orders to cancel.",
             "evidence": [ev("order-service", OS, "findUnpaidOlderThanHours")]}],
        "entities": {"questions": [{"key": "order cancel stock release", "question": "Does anything release reserved stock when an order is cancelled?",
                                    "priority": "high", "status": "UNRESOLVED"}]},
        "coverage": {"read": [OS, OC, OR], "notes": "simulated"}}
    p = os.path.join(ws, "raw", "topic", pids[0] + ".json")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1)
    print(p)


if __name__ == "__main__":
    if len(sys.argv) > 4 and sys.argv[3] == "--topic":
        topic(os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2]), sys.argv[4])
    else:
        main(os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2]))
