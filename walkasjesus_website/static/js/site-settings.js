(function () {
    'use strict';

    var storageKey = 'jc_site_typography';
    var fonts = {
        opendyslexic: '"OpenDyslexic", "Open Sans", Arial, sans-serif',
        'open-sans': '"Open Sans", Arial, sans-serif',
        arial: 'Arial, sans-serif',
        verdana: 'Verdana, sans-serif',
        georgia: 'Georgia, serif',
        times: '"Times New Roman", serif',
        system: 'system-ui, sans-serif'
    };
    var sizes = ['100', '110', '125', '150', '200'];
    var settings = { textFont: 'default', titleFont: 'default', size: '100' };
    var storageFailed = false;
    var root = document.documentElement;

    function reportStorageError(error) {
        storageFailed = true;
        console.warn('Could not read or save site typography settings.', error);
    }

    try {
        var stored = JSON.parse(localStorage.getItem(storageKey));
        if (stored && typeof stored === 'object') {
            ['textFont', 'titleFont'].forEach(function (key) {
                if (stored[key] === 'default' || Object.prototype.hasOwnProperty.call(fonts, stored[key])) {
                    settings[key] = stored[key];
                }
            });
            if (sizes.indexOf(stored.size) !== -1) {
                settings.size = stored.size;
            }
        }
    } catch (error) {
        reportStorageError(error);
    }

    function apply() {
        ['text', 'title'].forEach(function (kind) {
            var font = settings[kind + 'Font'];
            if (font === 'default') {
                root.removeAttribute('data-site-' + kind + '-font');
                root.style.removeProperty('--site-' + kind + '-font');
            } else {
                root.setAttribute('data-site-' + kind + '-font', font);
                root.style.setProperty('--site-' + kind + '-font', fonts[font]);
            }
        });
        if (settings.size === '100') {
            root.removeAttribute('data-site-font-size');
            root.style.removeProperty('--site-font-scale');
        } else {
            root.setAttribute('data-site-font-size', settings.size);
            root.style.setProperty('--site-font-scale', Number(settings.size) / 100);
        }
    }

    // Apply before the body is painted, including on cached pages.
    apply();

    document.addEventListener('DOMContentLoaded', function () {
        var controls = document.querySelectorAll('[data-site-setting]');
        var reset = document.getElementById('site-typography-reset');
        var errorMessage = document.getElementById('site-typography-error');
        var navbar = document.getElementById('ftco-navbar');

        if (navbar) {
            var navbarObserver = new ResizeObserver(function () {
                // Keep the full header's space when scrolling switches to the compact bar.
                if (!navbar.classList.contains('scrolled')) {
                    root.style.setProperty('--site-navbar-height', navbar.getBoundingClientRect().height + 'px');
                }
            });
            navbarObserver.observe(navbar);
        }

        function syncControls() {
            controls.forEach(function (control) {
                control.value = settings[control.dataset.siteSetting];
            });
            if (errorMessage) {
                errorMessage.hidden = !storageFailed;
            }
        }

        function save() {
            apply();
            try {
                localStorage.setItem(storageKey, JSON.stringify(settings));
                storageFailed = false;
            } catch (error) {
                reportStorageError(error);
            }
            syncControls();
        }

        controls.forEach(function (control) {
            control.addEventListener('change', function () {
                settings[control.dataset.siteSetting] = control.value;
                save();
            });
        });
        if (reset) {
            reset.addEventListener('click', function () {
                settings = { textFont: 'default', titleFont: 'default', size: '100' };
                save();
            });
        }
        syncControls();
    });
}());
