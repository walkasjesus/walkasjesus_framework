document.addEventListener('click', (event) => {
  const button = event.target.closest('.shorts-load-player');
  if (!button) return;
  const url = button.dataset.player;
  if (!/^https:\/\/www\.tiktok\.com\/player\/v1\/[0-9]{16,22}$/.test(url)) return;
  const frame = document.createElement('iframe');
  frame.src = url;
  frame.title = button.dataset.title || 'TikTok';
  frame.loading = 'lazy';
  frame.referrerPolicy = 'no-referrer';
  frame.setAttribute('sandbox', 'allow-scripts allow-same-origin allow-popups allow-popups-to-escape-sandbox');
  frame.setAttribute('allow', 'fullscreen; picture-in-picture');
  button.replaceWith(frame);
});
