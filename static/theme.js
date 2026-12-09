// Runs before the page draws, so a white- or dark-page user never sees a flash of the vellum colours.
(function () { var t = localStorage.getItem("vellum-theme"); if (t === "white" || t === "dark") document.documentElement.dataset.theme = t; })();
