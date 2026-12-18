# Scripted Conversation Evaluations

`evals/scenarios.yaml` contains 20 scripted multi-turn scenarios covering:
- Clinic FAQs (hours, insurance plans, unsupported insurance refusal, address)
- Availability checks (open weekday, closed weekend, public holiday)
- Booking, rescheduling with two-step confirmation, cancellation with two-step confirmation
- New-patient lead capture into the CRM table
- Emergency keyword escalation and explicit human handoff
- Handoff silencing (verifying the bot stays quiet after escalation)
- Webhook `wamid` idempotency and prompt-injection resistance

Run offline in CI (zero API keys):
```bash
uv run whatsapp-receptionist eval --offline
```

Run live against Azure OpenAI or Ollama:
```bash
PROVIDER=azure uv run whatsapp-receptionist eval --live
```
