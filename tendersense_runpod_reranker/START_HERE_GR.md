# Ξεκίνα εδώ — Runpod ↔ TenderSense

**ΣΗΜΕΙΟ ΣΤΟ RUNPOD:** `Serverless → Create an endpoint → Custom code → Deploy from a Docker image`.

**Μην πατήσεις ακόμη Deploy**: το Runpod ζητά URL ενός ήδη δημοσιευμένου **δικού μας Docker image**. Ούτε `runpod/pytorch:*` ούτε έτοιμο LLM API εκτελούν τον reranker σου όπως τον χρειάζεσαι.

## 1) Χωρίς να πειράξεις την παραγωγή, πάρε τις εκδόσεις του τωρινού CPU περιβάλλοντος

Συνδέσου μέσω SSH στον Hetzner και τρέξε:

```bash
docker ps --format '{{.Names}}'
```

Αν η εφαρμογή τρέχει ως container με όνομα `tendersense-ai`, από το φάκελο αυτού του πακέτου:

```bash
docker cp scripts/inspect_cpu_environment.py tendersense-ai:/tmp/inspect_cpu_environment.py
docker exec -w /tmp tendersense-ai python /tmp/inspect_cpu_environment.py
```

Το script **δεν αλλάζει το μοντέλο ή πακέτα**. Τυπώνει τις υπάρχουσες εκδόσεις Python packages και τα cached model revision hashes. Αν η υπηρεσία δεν είναι Docker container ή χρησιμοποιεί διαφορετικό Python environment, εκτέλεσε το script στο ακριβές environment όπου φορτώνει τον `CrossEncoder`.

## 2) Φτιάξε Docker image

Χρειάζεται Docker Hub λογαριασμός και Docker εγκατεστημένο εκεί που θα κάνεις build (όχι υποχρεωτικά στον production server). Ακολούθησε το `README_GR.md` για τα 4 `--build-arg` (τρεις εκδόσεις packages + συγκεκριμένο SHA revision μοντέλου) και `docker build`, `docker push`.

**Δεν υπάρχουν default versions:** σκόπιμα δεν μαντεύουμε τις εκδόσεις, επειδή απαιτείται score parity.

## 3) Συμπλήρωσε το Runpod endpoint

- Source: **Deploy from a Docker image**
- Container Image: το δικό σου δημοσιευμένο image π.χ. `docker.io/YOUR_USER/tendersense-reranker:v1.0.0`
- Endpoint Name: `tendersense-reranker-prod`
- Endpoint Type: **Queue**
- GPU: **24 GB**, 1 GPU/worker
- Active workers: **0**
- Max workers: **1**
- Execution timeout: **600s** αρχικά
- FlashBoot: αν εμφανίζεται, enabled
- Προσθέτεις κατάλληλο credit (ο λογαριασμός σου εμφανίζει $0.00)
- Δημιουργείς διακριτό API key με τα ελάχιστα αναγκαία δικαιώματα

Το endpoint URL παραμένει σταθερό αν και όταν οι GPU workers έχουν κλιμακωθεί στο 0. Με Active workers 0 το πρώτο job μπορεί να καθυστερήσει λόγω cold start.

## 4) Έλεγχος χωρίς αλλαγή παραγωγής

Σύμφωνα με το `README_GR.md`: πάρε πραγματικά Greek pairs *χωρίς εμπιστευτικά δεδομένα*, φτιάξε CPU baseline, στείλε 200 pairs, σύγκρινε απολύτως τα ίδια pairs στο GPU για numerically close scores και ίδια κατάταξη. Τα GPU/CPU float32 scores δεν είναι υποχρεωτικά bit-identical.

**Μην ενεργοποιήσεις παραγωγική δρομολόγηση** πριν ελεγχθούν versions, revision, parity, security, το κόστος και η δυνατότητα fallback σε CPU.

Το πακέτο ετοιμάστηκε και πέρασε ελαφρά τοπικά unit tests, αλλά **δεν έχει γίνει Docker build, GPU execution, ούτε σύνδεση στον λογαριασμό σου ή στον Hetzner server**.
