(function () {
    'use strict';
    const key = 'waj.external-video-consent.v2';
    const banner = document.getElementById('CookielawBanner');
    const players = Array.from(document.querySelectorAll('.shorts-external-player'));
    let decision = null;
    let previousDecision;
    let revision = 0;
    const visible = new Set();
    function storageError(failed) {
        document.querySelectorAll('[data-video-storage-error]').forEach((element) => { element.hidden = !failed; });
    }

    function read() {
        try {
            const value = localStorage.getItem(key);
            decision = value === 'allowed' || value === 'denied' ? value : null;
        } catch (error) {
            console.warn('Video permission could not be read.', error);
            decision = null;
            storageError(true);
        }
    }

    function failure(container) {
        container.replaceChildren();
        const message = document.createElement('p');
        message.setAttribute('role', 'alert');
        message.textContent = container.dataset.error;
        const link = document.createElement('a');
        link.href = container.dataset.fallback;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        link.textContent = container.dataset.open;
        container.append(message, link);
    }

    async function load(container) {
        if (decision !== 'allowed' || !visible.has(container) || container.dataset.loaded) return;
        container.dataset.loaded = 'true';
        const current = revision;
        const frame = document.createElement('iframe');
        frame.title = container.dataset.title || 'Video';
        frame.referrerPolicy = 'no-referrer';
        frame.setAttribute('allow', 'fullscreen; picture-in-picture');
        frame.addEventListener('error', () => failure(container));
        try {
            if (container.dataset.instagramEndpoint) {
                const response = await fetch(container.dataset.instagramEndpoint, { cache: 'no-store' });
                if (!response.ok) throw new Error('Instagram embed HTTP ' + response.status);
                const data = await response.json();
                if (typeof data.html !== 'string' || data.html.length > 131072) throw new Error('Invalid Instagram embed');
                frame.setAttribute('sandbox', 'allow-scripts allow-popups allow-popups-to-escape-sandbox');
                frame.srcdoc = data.html;
            } else {
                if (!/^https:\/\/www\.tiktok\.com\/player\/v1\/[0-9]{16,22}$/.test(container.dataset.shortPlayer)) {
                    throw new Error('Invalid TikTok player');
                }
                frame.setAttribute('sandbox', 'allow-scripts allow-same-origin allow-popups allow-popups-to-escape-sandbox');
                frame.src = container.dataset.shortPlayer;
            }
            if (current === revision && decision === 'allowed') container.replaceChildren(frame);
        } catch (error) {
            console.warn('Short video player could not be loaded.', error);
            if (current === revision && decision === 'allowed') failure(container);
        }
    }

    function render() {
        if (previousDecision !== decision) { revision += 1; previousDecision = decision; }
        players.forEach((container) => {
            if (decision !== 'allowed') {
                container.replaceChildren();
                const title = document.createElement('span');
                title.className = 'shorts-player-placeholder';
                title.textContent = container.dataset.title;
                container.append(title);
                delete container.dataset.loaded;
            } else load(container);
        });
        document.querySelectorAll('[data-video-toggle]').forEach((input) => { input.checked = decision === 'allowed'; });
        const cookie = document.cookie.split(';').some((item) => /^cookielaw_accepted=[01]$/.test(item.trim()));
        if (banner) banner.hidden = decision !== null && cookie;
        if (document.cookie.split(';').some((item) => item.trim() === 'cookielaw_accepted=1')) {
            const analytics = document.querySelector('[data-cookie-analytics-src]');
            if (analytics) {
                const script = document.createElement('script');
                script.src = analytics.dataset.cookieAnalyticsSrc;
                script.addEventListener('error', () => console.warn('Analytics script could not be loaded.'));
                analytics.replaceWith(script);
            }
        }
    }

    document.addEventListener('click', (event) => {
        const button = event.target.closest('[data-cookie-decision]');
        if (!button) return;
        const next = button.dataset.cookieDecision;
        try { localStorage.setItem(key, next); }
        catch (error) {
            console.warn('Video permission could not be saved.', error);
            storageError(true);
            return;
        }
        Cookielaw.createCookie('cookielaw_accepted', next === 'allowed' ? '1' : '0', 10 * 365,
            location.protocol === 'https:');
        decision = next;
        storageError(false);
        render();
        if (next === 'allowed') document.dispatchEvent(new Event('cookielawAccepted'));
    });
    document.addEventListener('change', (event) => {
        if (!event.target.matches('[data-video-toggle]')) return;
        const next = event.target.checked ? 'allowed' : 'denied';
        try { localStorage.setItem(key, next); }
        catch (error) {
            console.warn('Video permission could not be saved.', error);
            event.target.checked = decision === 'allowed';
            storageError(true);
            return;
        }
        decision = next;
        storageError(false);
        render();
    });
    window.addEventListener('storage', (event) => {
        if (event.key === key || event.key === null) { read(); render(); }
    });
    window.addEventListener('message', (event) => {
        if (event.origin !== 'https://www.tiktok.com' || !event.data ||
            !['onPlayerError', 'onError'].includes(event.data.type)) return;
        const container = players.find((item) => item.querySelector('iframe')?.contentWindow === event.source);
        if (container) { console.warn('TikTok player reported an error.'); failure(container); }
    });
    read();
    const observer = new IntersectionObserver((entries) => {
        entries.forEach((entry) => {
            if (entry.isIntersecting) { visible.add(entry.target); load(entry.target); }
        });
    });
    players.forEach((container) => observer.observe(container));
    render();
}());
