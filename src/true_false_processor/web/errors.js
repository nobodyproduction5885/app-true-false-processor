"use strict";

function showUnhandledWorkspaceError(error) {
  console.error(error);
  const toast = document.querySelector("#toast");
  if (!toast) return;
  toast.textContent = error && error.message ? error.message : "Something went wrong";
  toast.classList.add("show");
  window.setTimeout(() => toast.classList.remove("show"), 3000);
}

window.addEventListener("unhandledrejection", (event) => {
  event.preventDefault();
  showUnhandledWorkspaceError(event.reason);
});

window.addEventListener("error", (event) => {
  showUnhandledWorkspaceError(event.error || new Error(event.message));
});
