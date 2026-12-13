# Production Sahayak

A voice assistant ("sahayak" is Hindi for assistant) for the production floor of a garment factory, built on
the Gemini Live API.

The floor manager speaks the day's work. The agent saves it, says whether the pace and the sequence were right,
says what to cut or sew next, and tells the brand the same day when a delivery date moves.

Built by team DaDialogue for the *Build with Google Gemini* hackathon, problem statement 02:
Voice-Driven Agentic Workflow Automation.

**Live demo:** https://production-sahayak.web.app

The page at that address is served by Firebase Hosting and talks to the voice server on Cloud Run
(https://floor-voice-91075909729.us-central1.run.app, which also serves the same page).

## Why

A garment order is planned about three months before it is delivered. By the time cut panels reach the sewing
lines, about two months have passed and demand has moved: some colours are selling far faster than planned, others
slower. What is fed into the lines first is delivered first, so the choice made on the floor each morning decides
what is in stock.

Two things are missing today:

1. **The floor is not told what today's demand needs.** The floor manager decides from the fabric and cut panels
   at hand. The system that knows current demand is not something they open on a noisy floor.
2. **The brand hears late.** The day's work goes into a paper register, is keyed into the factory's system, and
   reaches the brand as a compiled update every one to four days.

Production Sahayak closes both gaps with one spoken update a day:

- **To the floor:** the sequence, worked out again from current demand, limited to what has fabric or cut panels ready.
- **To the brand:** delivery dates recalculated from work actually done, not from an estimate.

## What you can try

Open the demo, tap the microphone and talk in Hindi, Hinglish or English. You can interrupt the reply.

| Say | What happens |
|---|---|
| "What should I sew next?" | The most urgent order with cut panels ready, and why |
| "PO 4471 navy, sewing 1,200… no, 1,020" | The corrected entry goes on a card. Nothing is saved yet |
| "Confirm" | Saved. You hear pace against target, whether the sequence was followed, and what is next |
| "PO 4480, cutting 500" | An unknown order is caught and nothing is saved |
| "PO 4502 wine red fabric rejected, 2,500 pieces, new fabric by the 22nd" | The issue is logged, the queue re-ranks, and the date change waits for a person |
| "How is my month going?" | Pace and sequence adherence for cutting and sewing |
| "Which orders will be late?" | Projected dates against the dates promised to the brand |

The Production board (Sequence, Pipeline, Performance, Brand view, Issues, Action log) opens over the chat.
The chip in the header shows response time: end of your speech to the first sound of the reply.

All orders, names and numbers are invented. Every visitor gets a fresh copy and nothing is stored.

## How it works

```
Browser ── microphone audio (16 kHz PCM) ──▶ FastAPI on Cloud Run ──▶ ADK runner ──▶ Gemini Live (gemini-3.8-live, Vertex AI)
        ◀─ agent voice (24 kHz PCM), transcripts, cards ──────────────┘                  │ tool calls
                                                                                         ▼
                                                              rules on the session's mock data (engine.py)
```

- **One speech-to-speech model.** Gemini Live hears the manager and speaks the reply, handles interruption and
  switches language with the speaker. There is no separate speech-to-text or text-to-speech step.
- **Eight tools** (`app/agent.py`): `propose_update`, `confirm_update`, `cancel_update`, `get_next_up`,
  `get_order_status`, `get_performance`, `get_delivery_outlook`, `log_issue`.
- **Rules, not the model, decide every number** (`app/engine.py`). The model chooses the tool and words the answer.
  - *Sequence:* lowest days of stock cover first (brand stock ÷ current rate of sale), among orders that have
    fabric in-house (to cut) or cut panels ready (to sew).
  - *Pace:* today's output against two targets: management's fixed daily target, and the catch-up pace needed to
    clear the month's backlog in the days left.
  - *Delivery dates:* the floor is run forward day by day at its recent actual pace, in the advised sequence.
    Every saved entry recalculates the dates, and the brand is told of each one that moved.
- **Confirm before save, enforced in code.** `propose_update` only stages an entry. `confirm_update` saves the staged
  entry and nothing else, so a spoken correction replaces the staged one.
- **A person in the loop.** The agent can move a *projected* date. Changing the date *promised* to the brand waits
  for the merchandiser's Approve button.
- **Cards.** Each tool result also draws a metric card in the conversation that points to the full view.

## Run it locally

```bash
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                               # set your Google Cloud project
gcloud auth application-default login
uvicorn app.main:app --port 8080
```

Open http://localhost:8080 in Chrome. Tests: `pip install pytest && pytest`.

## Deploy

```bash
gcloud run deploy floor-voice --source . --region us-central1 --allow-unauthenticated \
  --service-account <an account with roles/aiplatform.user> --timeout 3600 \
  --set-env-vars GOOGLE_GENAI_USE_ENTERPRISE=True,GOOGLE_CLOUD_PROJECT=<project>,GOOGLE_CLOUD_LOCATION=us-central1
```

## What a spoken update costs

Measured on 13 December 2026. The app was run locally against `gemini-3.8-live` on Vertex AI, and the token counts
that Gemini returns with each reply were written to a file. One update was four spoken exchanges: ask what to sew
next, log a sewing quantity, confirm it, and report a fabric rejection. It took about 70 seconds from start to finish.

| Tokens billed | Run 1 | Run 2 | Price per 1M tokens |
|---|---|---|---|
| Text in (instructions, tool results, earlier turns) | 18,131 | 20,043 | $0.75 |
| Audio in | 4,396 | 3,865 | $3.00 |
| Audio out | 806 | 621 | $12.00 |
| Text out and reasoning | 1,172 | 1,283 | $4.50 |
| **Total** | **24,505** | **25,812** | |
| **Cost of the update** | **$0.042** | **$0.040** | |

- **About ₹4 an update**, at an assumed ₹90 to the dollar.
- **Most of the tokens are text in.** The Live API bills the whole conversation so far on every turn, and each
  exchange is two model turns: the tool call, then the spoken reply. The instructions and tool descriptions alone
  are about 1,900 tokens, sent eight or nine times in one update.
- **A month for 40 sewing lines:** 40 lines × 26 working days × one update a day is 1,040 updates, about ₹4,000 of
  model cost. With an estimate of ₹2,000 for hosting on Cloud Run (not measured), that is about ₹6,000 a month.
- **Limits of this measurement:** two runs, in English, with test speech from a speech synthesiser. A longer update
  costs more than in proportion, because earlier turns are billed again on each new turn.

Prices are from the "Gemini 3.8 Live API" rows of Google Cloud's
[pricing page](https://cloud.google.com/model-garden/pricing), read on 13 December 2026.

## What this prototype does not do

- **One combined system is assumed.** In practice the factory's system and the brand's are separate; a link between
  them, or a hand-off through the merchandiser, has to be built.
- **The sequence rule is simple.** It ignores line efficiency, changeover cost and which line gets which order.
  Entries are for the whole floor, not per sewing line, and not per size.
- **Demand, stock and order data are mocked**, as are the notices to the brand. Past days are seeded daily totals.
- **Noise handling** is the browser's own noise suppression and echo cancelling.

## Layout

```
app/engine.py     rules: sequence, pace, delivery dates
app/data.py       mock orders and history
app/session.py    one visitor's session: tool logic, cards, action log, approvals
app/agent.py      the ADK agent, its instructions and tools
app/main.py       FastAPI server and the audio WebSocket
app/static/       the screen (plain HTML, CSS and JavaScript)
tests/            flow tests that run without the model
```

The audio WebSocket follows the pattern of Google's ADK bidirectional streaming sample.
