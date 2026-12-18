DPW_VMI_ADAPTER_DIR := packages/adapters/dpw-vmi
DPW_VMI_POST_WEBHOOK := $(DPW_VMI_ADAPTER_DIR)/scripts/post-webhook
DPW_VMI_LOCAL_S3_OBJECT := $(API_DIR)/$(DPW_VMI_ADAPTER_DIR)/scripts/local-s3-object
# Use committed mock values without optional developer secrets overriding them.
VMI_INVITATION_MOCK_RUN := $(RUN_NO_SYNC) \
	--env-file .envs/.local/.django \
	--env-file .envs/.local/.postgres \
	--env-file .envs/.local/.adapters
VMI_INVITATION_MOCK_ENV := CDLE_ADAPTER_ENABLED=False DPW_VMI_ADAPTER_ENABLED=True \
	DPW_VMI_LEGACY_WEBHOOK_PROGRAM_ID= \
	DPW_VMI_METRICS_ATTRIBUTES='{"source":"vmi-e2e"}' \
	DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1,host.docker.internal \
	AUTH_CLIENT_PROGRAM_MAP='{"local-client":"cobees"}' \
	COBEES_VMI_INVITATIONS_ENABLED=True \
	COBEES_VMI_INVITATION_BASE_URL=http://127.0.0.1:8910 \
	COBEES_VMI_INVITATION_API_KEY=local-mock-invitation-key

.PHONY: vmi-report-submission
vmi-report-submission: ## post a sample VMI ReportSubmission webhook event
	$(LOCAL_RUN) $(DPW_VMI_POST_WEBHOOK) \
		$(DPW_VMI_ADAPTER_DIR)/scripts/report-submission.json

.PHONY: vmi-transmission-complete
vmi-transmission-complete: ## post a sample VMI TransmissionComplete webhook event
	$(LOCAL_RUN) $(DPW_VMI_POST_WEBHOOK) \
		$(DPW_VMI_ADAPTER_DIR)/scripts/transmission-complete.json

.PHONY: vmi-webhook-events
vmi-webhook-events: vmi-report-submission vmi-transmission-complete ## post both sample VMI webhook events

.PHONY: vmi-webhook-listener-mock
vmi-webhook-listener-mock: ## run a local receiver for testing forwarded VMI webhooks
	$(COMPOSE) up program-webhook-mock -d

.PHONY: vmi-invitation-mock
vmi-invitation-mock: ## run a local DPW invitation API mock
	$(COMPOSE) up -d --force-recreate dpw-invitation-mock

.PHONY: run-vmi-invitation
run-vmi-invitation: local-services-up vmi-webhook-listener-mock vmi-invitation-mock ## run IVaaS with the local invitation mock
	$(VMI_INVITATION_MOCK_RUN) env $(VMI_INVITATION_MOCK_ENV) python manage.py migrate --noinput
	$(VMI_INVITATION_MOCK_RUN) env $(VMI_INVITATION_MOCK_ENV) \
		uvicorn config.asgi:application --reload --host 0.0.0.0 --port 8001

.PHONY: test-e2e-vmi-invitation
test-e2e-vmi-invitation: E2E_ENV := --env-file e2e_tests/local.env
test-e2e-vmi-invitation: ## run the local invitation-to-webhook HTTP E2E test
	PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 uv run --project $(API_DIR) --no-sync $(E2E_ENV) \
		env E2E_BASE_URL=http://127.0.0.1:8001 \
		python -m pytest -c e2e_tests/pytest.ini e2e_tests/test_dpw_vmi_invitation.py

.PHONY: vmi-process-deliveries
vmi-process-deliveries: ## process due VMI document deliveries and exit
	$(MANAGE) process_vmi_deliveries

.PHONY: test-vmi-integration
test-vmi-integration: db-up fakecloud-up ## test VMI document delivery against FakeCloud
	$(LOCAL_RUN) env DPW_VMI_TEST_S3_ENDPOINT=http://127.0.0.1:4566 \
		pytest --no-cov tests/webhook_adapters/dpw_vmi_adapter/test_s3_delivery.py::test_fakecloud_worker_copies_exact_archive

.PHONY: vmi-s3-upload
vmi-s3-upload: fakecloud-up ## upload a generated .tar.gz containing an empty .pdf to OBJECT_KEY=<object-key> in the local VMI inbox
	@$(DPW_VMI_LOCAL_S3_OBJECT) upload "$$OBJECT_KEY"

.PHONY: vmi-s3-head
vmi-s3-head: ## inspect OBJECT_KEY=<object-key> in the local VMI inbox
	@$(DPW_VMI_LOCAL_S3_OBJECT) head "$$OBJECT_KEY"
