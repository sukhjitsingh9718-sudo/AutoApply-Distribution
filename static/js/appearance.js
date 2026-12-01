/* Runs before paint. Browser-local appearance never changes candidate settings. */
try {
  document.documentElement.dataset.theme =
    localStorage.getItem("autoapply-theme") || "light";
  if (localStorage.getItem("autoapply-sidebar") === "collapsed")
    document.documentElement.classList.add("sidebar-collapsed");
} catch {
  document.documentElement.dataset.theme = "light";
}
