(function () {
    'use strict';
    const preferenceKey = 'waj.music-provider.v1';
    const consentKey = 'waj.spotify-consent.v1';
    let preference = 'youtube';
    let allowed = false;
    let storageFailed = false;
    let sections = [];

    function readSettings() {
        try {
            preference = localStorage.getItem(preferenceKey) === 'spotify' ? 'spotify' : 'youtube';
            allowed = localStorage.getItem(consentKey) === 'allowed';
        } catch (error) {
            allowed = false;
            storageFailed = true;
            console.warn('Device music settings could not be read.', error);
        }
    }

    function save(key, value) {
        try {
            if (value === null) localStorage.removeItem(key);
            else localStorage.setItem(key, value);
        } catch (error) {
            storageFailed = true;
            console.warn('Device music settings could not be saved.', error);
        }
    }

    function provider(card) {
        if (card.querySelector('[data-music-' + preference + ']')) return preference;
        return card.querySelector('[data-music-youtube]') ? 'youtube' : 'spotify';
    }

    function renderCard(card) {
        if (!card.musicVisible) return;
        const selected = provider(card);
        const state = selected + ':' + allowed;
        if (card.dataset.musicState === state) return;
        card.dataset.musicState = state;
        const player = card.querySelector('[data-music-player]');
        player.replaceChildren();
        const template = card.querySelector('[data-music-' + (
            selected === 'spotify' && !allowed ? 'spotify-link' : selected
        ) + ']');
        if (template) player.append(template.content.cloneNode(true));
    }

    function render() {
        sections.forEach(function (section) {
            const cards = Array.from(section.querySelectorAll('[data-music-card]'));
            cards.forEach(renderCard);
            section.querySelectorAll('[data-music-provider]').forEach(function (tab) {
                const active = tab.dataset.musicProvider === preference;
                tab.setAttribute('aria-selected', String(active));
                tab.classList.toggle('active', active);
                tab.tabIndex = active ? 0 : -1;
                if (active) section.querySelector('[data-music-players]').setAttribute('aria-labelledby', tab.id);
            });
            const needsConsent = cards.some(function (card) {
                return provider(card) === 'spotify' && card.querySelector('[data-music-spotify]');
            });
            const consent = section.querySelector('[data-music-consent]');
            consent.hidden = allowed || !needsConsent;
            section.querySelector('[data-music-revoke]').hidden = !allowed || !section.querySelector('[data-music-spotify]');
            const warning = section.querySelector('[data-music-storage-error]');
            warning.hidden = !storageFailed;
            warning.textContent = storageFailed ? section.dataset.storageError : '';
        });
    }

    function select(value) {
        preference = value;
        save(preferenceKey, preference);
        render();
    }

    function initialize() {
        sections = Array.from(document.querySelectorAll('[data-music-section]'));
        if (!sections.length) return;
        readSettings();
        const observer = 'IntersectionObserver' in window ? new IntersectionObserver(function (entries) {
            entries.forEach(function (entry) {
                if (!entry.isIntersecting) return;
                entry.target.musicVisible = true;
                observer.unobserve(entry.target);
            });
            render();
        }, { rootMargin: '300px' }) : null;
        sections.forEach(function (section) {
            section.querySelectorAll('[data-music-card]').forEach(function (card) {
                card.musicVisible = !observer;
                if (observer) observer.observe(card);
            });
            section.querySelectorAll('[data-music-provider]').forEach(function (tab) {
                tab.addEventListener('click', function () { select(tab.dataset.musicProvider); });
                tab.addEventListener('keydown', function (event) {
                    const tabs = Array.from(section.querySelectorAll('[data-music-provider]'));
                    let index = tabs.indexOf(tab);
                    if (event.key === 'ArrowRight' || event.key === 'ArrowLeft') index = (index + 1) % tabs.length;
                    else if (event.key === 'Home') index = 0;
                    else if (event.key === 'End') index = tabs.length - 1;
                    else return;
                    event.preventDefault();
                    tabs[index].focus();
                    select(tabs[index].dataset.musicProvider);
                });
            });
            section.querySelector('[data-music-allow]').addEventListener('click', function () {
                allowed = true;
                save(consentKey, 'allowed');
                render();
            });
            section.querySelector('[data-music-revoke]').addEventListener('click', function () {
                allowed = false;
                save(consentKey, null);
                render();
            });
        });
        window.addEventListener('storage', function (event) {
            if (event.key === preferenceKey || event.key === consentKey || event.key === null) {
                readSettings();
                render();
            }
        });
        render();
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', initialize);
    else initialize();
}());
