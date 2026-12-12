(() => {
  document.querySelectorAll(".feed-prompt-copy").forEach((button) => {
    button.addEventListener("click", async () => {
      const prompt = button.closest(".feed-post")?.querySelector(".feed-prompt-text")?.textContent ?? "";
      const status = button.querySelector(".feed-copy-status");
      try {
        if (navigator.clipboard && window.isSecureContext) {
          await navigator.clipboard.writeText(prompt);
        } else {
          const field = document.createElement("textarea");
          field.value = prompt;
          field.setAttribute("readonly", "");
          field.style.position = "fixed";
          field.style.opacity = "0";
          document.body.appendChild(field);
          field.select();
          const copied = document.execCommand("copy");
          field.remove();
          if (!copied) throw new Error("Clipboard copy failed");
        }
        if (status) status.textContent = "Copied!";
      } catch (_) {
        if (status) status.textContent = "Copy failed";
      }
      window.setTimeout(() => {
        if (status) status.textContent = "";
      }, 2200);
    });
  });
})();
