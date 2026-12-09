// Runs before the page draws, so a white-theme user never sees a flash of the vellum colours.
(function () { var t = localStorage.getItem("vellum-theme"); if (t === "white") document.documentElement.dataset.theme = "white"; })();
