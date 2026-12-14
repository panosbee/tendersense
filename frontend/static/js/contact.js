(function () {
    var params = new URLSearchParams(window.location.search);
    var edition = params.get("edition");
    var lang = params.get("lang");
    if (!edition) return;
    var note = document.getElementById("edition-note");
    if (!note) return;
    var isPlus = edition === "enterprise_plus";
    note.textContent = lang === "en"
        ? "You are enquiring about " + (isPlus ? "Enterprise+" : "Enterprise") +
          ". We will discuss organizational scope, deployment and partnership."
        : "Ενδιαφέρεστε για " + (isPlus ? "Enterprise+" : "Enterprise") +
          ". Θα συζητήσουμε αντικείμενο, υλοποίηση και μοντέλο συνεργασίας.";
    note.classList.remove("hidden");
    var mail = document.querySelector('a[href^="mailto:"]');
    if (mail) {
        mail.href = "mailto:skouras@infosphereco.com?subject=" +
            encodeURIComponent((isPlus ? "Enterprise+" : "Enterprise") + " access enquiry");
    }
})();
