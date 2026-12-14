# TenderSense OS — Runpod Serverless GPU Reranker

## Ακριβής ταυτότητα μοντέλου

| Παράμετρος | Τιμή |
|---|---|
| Model | `BAAI/bge-reranker-v2-m3` |
| Service σήμερα | `tendersense-ai` |
| Inference | `sentence_transformers.CrossEncoder` |
| `max_length` | `1024` |
| `batch_size` | `16` |
| GPU dtype | `torch.float32`, χωρίς FP16/BF16/INT8 ή TF32 |
| GPU pool | `24 GB` |
| Endpoint | Queue-based Serverless |
| Active / Maximum workers | `0` / `1` |

**Προτεραιότητα: να διατηρηθεί η ίδια συνάρτηση βαθμολόγησης.** Το worker χρησιμοποιεί την default `CrossEncoder.predict` activation χωρίς επιπλέον sigmoid/softmax. Πρέπει όμως να ελέγξουμε ότι η υπάρχουσα εφαρμογή πράγματι χρησιμοποιεί αυτή τη default συμπεριφορά (και όχι δικό της normalization). Το GPU FP32 δεν εγγυάται ταυτόσημα CPU/GPU αποτελέσματα σε κάθε δεκαδικό: η αποδοχή γίνεται με πραγματικό parity test.

## 1. Βρες ακριβείς εκδόσεις και revision στον υπάρχοντα server

Εκτέλεσε **μέσα στο ίδιο Python environment** του `tendersense-ai` (χωρίς να εγκαταστήσεις ή αναβαθμίσεις πακέτα):

```bash
python scripts/inspect_cpu_environment.py
```

Δημιουργείται `cpu_environment.json` με τις εκδόσεις `sentence-transformers`, `transformers`, `tokenizers`, `torch` και τα cached Hugging Face model revisions. Αν υπάρχουν πολλά revisions πρέπει να προσδιορίσεις ποιο χρησιμοποιεί η production εφαρμογή. Το Dockerfile **δεν** επιλέγει αυθαίρετα άλλο revision.

Η βάση `runpod/pytorch:1.5.0-cu1281-torch280-ubuntu2404` χρησιμοποιεί PyTorch 2.8.0/CUDA 12.8, όπως στην οθόνη σου. Αν η CPU εκτελεί άλλη PyTorch έκδοση, η πιθανότητα μικρών αριθμητικών διαφορών αυξάνεται. Μπορεί να χρειαστεί προσαρμογή της CUDA βάσης, εφόσον δεν συγκρούεται με τον driver.

## 2. Κατασκευή και δημοσίευση του custom Docker image

Από το directory του project σε μηχάνημα με Docker:

```bash
docker build --platform linux/amd64 \
  --build-arg ST_VERSION='<CPU_SENTENCE_TRANSFORMERS_VERSION>' \
  --build-arg TRANSFORMERS_VERSION='<CPU_TRANSFORMERS_VERSION>' \
  --build-arg TOKENIZERS_VERSION='<CPU_TOKENIZERS_VERSION>' \
  --build-arg MODEL_REVISION='<CPU_HUGGINGFACE_COMMIT_SHA>' \
  -t <DOCKERHUB_USERNAME>/tendersense-reranker:v1.0.0 .

docker login
docker push <DOCKERHUB_USERNAME>/tendersense-reranker:v1.0.0
```

Αντικατάστησε όλα τα placeholders από το manifest. Το build αποτυγχάνει αν δεν δοθούν. Αν εκδόσεις `transformers`/`tokenizers` δεν είναι συμβατές με τον PyTorch 2.8, πρέπει να ελεγχθούν οι εξαρτήσεις — **δεν αλλάζουμε production version στα τυφλά**. Το image περιλαμβάνει offline/immutable snapshot του μοντέλου ώστε κάθε cold start να μη χρειάζεται download Hugging Face weights. Το μέγεθος μπορεί να είναι μεγάλο λόγω CUDA και weights.

Για production, κράτησε **immutable Docker image digest**, όχι μεταβαλλόμενο `:latest`.

## 3. Runpod Console: Δημιουργία μόνιμου endpoint

`Serverless → Create an endpoint → Custom code → Deploy from a Docker image`.

- Name: `tendersense-reranker-prod`
- Docker image: `<DOCKERHUB_USERNAME>/tendersense-reranker:v1.0.0` (ιδανικά immutable digest).
- Type: **Queue-based**, όχι Pod / LLM API / Image API.
- GPU: κατηγορία **24GB** (`L4 / A5000 / RTX 3090`).
- GPUs per worker: `1`.
- Active workers: `0`.
- Max workers: `1`.
- FlashBoot: on (εφόσον προσφέρεται).
- Idle timeout: αρχικά 10–30 δευτερόλεπτα, προσαρμόζεται από metrics.
- Execution timeout: αρχικά 600s, παρακολουθούμε χρόνο για 200 pairs/job.
- API key: από Runpod Credentials, μόνο ως production secret στο Hetzner, **ποτέ** στο code/image.
- Υπόλοιπο: ο λογαριασμός εμφανίζει `$0.00` — απαιτείται διαθέσιμο ποσό για να γίνουν χρεώσιμα jobs.

## 4. Η μόνιμη διασύνδεση (χωρίς πάντα ενεργή GPU)

Αφού δημιουργηθεί endpoint λαμβάνεις **μόνιμο** `ENDPOINT_ID`, ανεξάρτητο από το αν υπάρχει ενεργός worker. Οι workers ενεργοποιούνται όταν έρχονται jobs.

Στο Hetzner:

```bash
export RUNPOD_ENDPOINT_ID='YOUR_REAL_ENDPOINT_ID'
export RUNPOD_API_KEY='YOUR_REAL_SECRET_API_KEY'
```

Υποβολή ενός job (με δικά μας, μη εμπιστευτικά παραδείγματα):

```bash
curl -sS -X POST "https://api.runpod.ai/v2/${RUNPOD_ENDPOINT_ID}/run" \
  -H "Authorization: Bearer ${RUNPOD_API_KEY}" \
  -H 'Content-Type: application/json' \
  --data-binary @examples/test_input.json
```

Καταγράφεις το `id` και ελέγχεις:

```bash
curl -sS "https://api.runpod.ai/v2/${RUNPOD_ENDPOINT_ID}/status/<JOB_ID>" \
  -H "Authorization: Bearer ${RUNPOD_API_KEY}"
```

Το `status=COMPLETED` θα επιστρέψει στη θέση `output` ένα JSON με `request_id`, `scores` (ίδια σειρά με τα input pairs), `count`, `model`, `model_revision`, `max_length`, `batch_size`, `dtype`, `elapsed_ms`. **Δεν επιστρέφει άλλη βαθμονόμηση score, sigmoid ή ταξινομημένη κατάταξη.**

## 5. Parity: 200 πραγματικά Greek pairs πριν γυρίσουμε production

Εξάγεις στην τοπική υποδομή 200 αντιπροσωπευτικά pairs, ιδανικά αρκετά queries με πολλαπλά candidate passages:

```json
[["ερώτηση στα ελληνικά", "κείμενο εγγράφου στα ελληνικά"]]
```

Εάν περιέχουν ιδιωτικά στοιχεία πελατών **μην** τα ανεβάσεις στο Runpod πριν επιβεβαιωθούν οι κατάλληλοι όροι επεξεργασίας και περιοχή φιλοξενίας.

Στο **ίδιο** Python environment της υπάρχουσας υπηρεσίας CPU:

```bash
python scripts/cpu_baseline.py --pairs real_greek_pairs.json --out cpu_baseline.json
```

Το script προϋποθέτει ότι σήμερα η εφαρμογή καλεί `CrossEncoder.predict` χωρίς άλλο preprocessing/activation. Αν όχι, η baseline πρέπει να εξαχθεί από την ίδια τη production inference function.

Μετά, σε μηχάνημα με πρόσβαση στο endpoint:

```bash
python -m pip install requests
python scripts/runpod_client.py --pairs cpu_baseline.json --out gpu_scores.json
python scripts/check_parity.py --cpu cpu_baseline.json --gpu gpu_scores.json --tolerance 0.001
```

Το όριο `0.001` είναι **αρχικό κριτήριο**, όχι πρόβλεψη αριθμητικού drift. Αναφέρει max/mean absolute difference, αριθμό pairs έξω από το όριο και rank inversions ανά κοινό query. Πριν κρίνουμε το αποτέλεσμα πρέπει να δούμε τι εύρος scores χρησιμοποιεί η σημερινή υπηρεσία.

## 6. Ασφαλής παραγωγική μετάβαση

1. `TENDERSENSE_GPU_RERANK_ENABLED=false` αρχικά — καμία αλλαγή στα production scores.
2. Σύνδεσε τον client με **το υπάρχον persistent MongoDB/scheduler job queue** του TenderSense. Το `scripts/runpod_client.py` είναι έτοιμο παράδειγμα API client, **όχι ολοκληρωμένη integration με την άγνωστη εσωτερική σου βάση**.
3. Χώριζε τα 90.000 pairs/ημέρα σε jobs μέχρι 200 pairs ανά job· σε μέγιστο φορτίο περίπου 450 jobs/ημέρα.
4. Δημιούργησε idempotency key από tender ID / model revision / batch index και αποθήκευσε το Runpod job ID πριν ξεκινήσει polling.
5. **Όχι τυφλό retry** σε αμφίβολο POST timeout: μπορεί να έχει γίνει ήδη αποδεκτό, οπότε διπλό POST σημαίνει διπλή χρέωση.
6. Poll `/status/{id}`· η Runpod κρατά τα αποτελέσματα `/run` για **30 λεπτά μετά την ολοκλήρωση**, συνεπώς κάνε άμεσο persist ή χρησιμοποιήσε επαληθευμένα webhooks.
7. Benchmark latency, throughput, max_length distribution, FP32 score delta, rank stability, cold starts, και πραγματική χρέωση.
8. Ενεργοποίησε το feature flag μόνο μετά από parity approval. Κράτα CPU fallback και rollback.

## 7. Privacy / ασφάλεια

- Ο worker δεν συνδέεται σε MongoDB, Qdrant, .env, VPN ή παραγωγικό server: **δεν του δίνονται τέτοια credentials**.
- Μόνο outbound HTTPS API από Hetzner και δικό σου API key.
- Δεν καταγράφουμε τα ίδια τα κείμενα στο worker log.
- Αν το query προέρχεται από ιδιωτικό product catalog, να ελεγχθούν DPA, διαθέσιμες περιοχές, όροι εμπιστευτικότητας και αποστολή δεδομένων πριν γίνει οποιοδήποτε live processing.
- Monitoring: billed GPU time, queue age, throughput, job failures, score drift, cold start, API budget.

## 8. Τοπικά unit tests (χωρίς CUDA)

```bash
python -m unittest discover -s tests -v
```

Οι δοκιμές ελέγχουν είσοδο, αμετάβλητες σταθερές, σειρά scores και εργαλείο parity. **Δεν έχει γίνει build ή εκτέλεση Docker σε GPU**, και δεν έχει γίνει deploy στο λογαριασμό σου από αυτό το project.

## Επίσημη τεκμηρίωση

- https://docs.runpod.io/serverless/workers/handler-functions
- https://docs.runpod.io/serverless/workers/deploy
- https://docs.runpod.io/serverless/endpoints/endpoint-configurations
- https://docs.runpod.io/serverless/endpoints/send-requests
- https://www.sbert.net/docs/package_reference/cross_encoder/model.html
