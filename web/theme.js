// Runs before the page is drawn, so a chosen light or dark theme doesn't flash the other one first.
try { const t = localStorage.getItem("jak-theme"); if (t === "light" || t === "dark") document.documentElement.dataset.theme = t; } catch {}
