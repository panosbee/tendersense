# TenderSense Browser Extension (Manifest V3)

Γρήγορη αναζήτηση εταιρειών/συμβάσεων από το Public API v1.

## Εγκατάσταση (unpacked)

1. Chrome → `chrome://extensions` → ενεργοποίησε **Developer mode**.
2. **Load unpacked** → επίλεξε τον φάκελο `extension/`.
3. Άνοιξε το popup → βάλε το **API key** σου από
   `Settings → API & MCP` (μορφή `ts_live_…`).
4. Γράψε ΑΦΜ ή επωνυμία και πάτησε Αναζήτηση.

## Σημειώσεις

- Κάθε αναζήτηση καταναλώνει **credits** του οργανισμού (Public API).
- Το key αποθηκεύεται **μόνο** στο `chrome.storage.local` της συσκευής.
- Default server: `https://tendersense.gr`. Για org host άλλαξε το
  `ts_api_base` στο storage (DevTools → Application → Storage).
- Δεν γίνεται injection σε σελίδες τρίτων· μόνο explicit αναζήτηση από
  το popup (activeTab + host permission στο tendersense.gr).
