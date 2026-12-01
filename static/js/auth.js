/* ═══════════════════════════════════════════════════════════════
   AUTH — inject Bearer token on all /api/ requests
   ═══════════════════════════════════════════════════════════════ */

const _apiToken = window.__apiToken || '';
const _origFetch = window.fetch;
window.fetch = function(url, opts = {}) {
  if (typeof url === 'string' && url.startsWith('/api/')) {
    opts.headers = opts.headers || {};
    if (opts.headers instanceof Headers) {
      opts.headers.set('Authorization', 'Bearer ' + _apiToken);
    } else {
      opts.headers['Authorization'] = 'Bearer ' + _apiToken;
    }
  }
  return _origFetch.call(this, url, opts);
};

// File navigation cannot attach Bearer headers. Fetch protected files first.
export async function authenticatedFileUrl(path) {
  if (typeof path !== 'string' || !path.startsWith('/api/')) throw new Error('Use a local application file');
  const response = await fetch(path, {redirect: 'error'});
  if (!response.ok) throw new Error('Protected file unavailable; refresh the dashboard and retry');
  return URL.createObjectURL(await response.blob());
}
export async function downloadAuthenticatedFile(path, filename) {
  const url = await authenticatedFileUrl(path);
  const link = document.createElement('a');link.href = url;link.download = filename;
  link.click();setTimeout(() => URL.revokeObjectURL(url), 60000);
}
document.addEventListener('click', async event => {
  const link = event.target.closest?.('a[data-auth-download]');
  if (!link) return;
  event.preventDefault();
  try { await downloadAuthenticatedFile(link.getAttribute('href'), link.dataset.authDownload); }
  catch (error) { alert(error.message); }
});
