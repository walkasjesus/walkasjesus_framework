(function () {
    'use strict';

    var root = document.documentElement;
    var storageKey = 'jc_step_study_mode';
    var invitationStorageKeys = {
        step: 'jc_step_hide_study_invitation',
        law: 'jc_law_hide_study_invitation'
    };
    var study = false;
    var storageFailed = false;

    function reportStorageError(error) {
        storageFailed = true;
        console.warn('Could not read or save step display preference.', error);
    }

    try {
        study = localStorage.getItem(storageKey) === 'study';
    } catch (error) {
        reportStorageError(error);
    }
    root.setAttribute('data-step-view', study ? 'study' : 'read');
    try {
        Object.keys(invitationStorageKeys).forEach(function (kind) {
            if (localStorage.getItem(invitationStorageKeys[kind]) === '1') {
                root.setAttribute('data-study-invitation-hidden-' + kind, 'true');
            }
        });
    } catch (error) {
        console.warn('Could not read the study tools suggestion preference.', error);
    }

    document.addEventListener('DOMContentLoaded', function () {
        var controls = document.querySelectorAll('[data-study-mode-toggle]');
        var errorMessages = document.querySelectorAll('[data-study-mode-error]');
        var menu = document.querySelector('.step-section-menu');
        var invitation = document.querySelector('[data-study-invitation]');
        if (invitation) {
            var invitationKind = invitation.getAttribute('data-study-invitation');
            invitation.querySelector('[data-study-invitation-close]').addEventListener('click', function () {
                invitation.hidden = true;
            });
            invitation.querySelector('[data-study-invitation-hide]').addEventListener('click', function () {
                try {
                    localStorage.setItem(invitationStorageKeys[invitationKind], '1');
                    root.setAttribute('data-study-invitation-hidden-' + invitationKind, 'true');
                } catch (error) {
                    console.warn('Could not save the study tools suggestion preference.', error);
                    invitation.querySelector('[data-study-invitation-error]').hidden = false;
                }
            });
        }

        function apply() {
            root.setAttribute('data-step-view', study ? 'study' : 'read');
            controls.forEach(function (control) {
                control.checked = study;
            });
            errorMessages.forEach(function (message) {
                message.hidden = !storageFailed;
            });
            document.querySelectorAll('.step-bible-group').forEach(function (group) {
                group.open = study || group.hasAttribute('data-step-default-open');
            });
            document.dispatchEvent(new CustomEvent('waj:step-study-mode', { detail: { study: study } }));
        }

        controls.forEach(function (control) {
            control.addEventListener('change', function () {
                study = control.checked;
                try {
                    localStorage.setItem(storageKey, study ? 'study' : 'read');
                    storageFailed = false;
                } catch (error) {
                    reportStorageError(error);
                }
                apply();
            });
        });
        window.addEventListener('storage', function (event) {
            if (event.key === storageKey || event.key === null) {
                study = event.key === storageKey && event.newValue === 'study';
                apply();
            }
        });
        apply();
        if (!menu) {
            return;
        }
        var menuToggle = menu.querySelector('.step-menu-toggle');
        var menuDismissed = false;

        function syncMenu() {
            var expanded = !menuDismissed &&
                (menu.matches(':hover') || menu.contains(document.activeElement));
            menu.classList.toggle('is-expanded', expanded);
            menuToggle.setAttribute('aria-expanded', String(expanded));
        }
        function dismissMenu() {
            menuDismissed = true;
            syncMenu();
        }
        menuToggle.addEventListener('click', dismissMenu);
        menu.addEventListener('mouseenter', function () {
            menuDismissed = false;
            syncMenu();
        });
        menu.addEventListener('mouseleave', syncMenu);
        menu.addEventListener('focusin', function (event) {
            if (event.target.matches(':focus-visible')) {
                menuDismissed = false;
            }
            syncMenu();
        });
        menu.addEventListener('focusout', function () {
            window.setTimeout(function () {
                if (!menu.contains(document.activeElement)) {
                    menuDismissed = false;
                }
                syncMenu();
            }, 0);
        });
        menu.addEventListener('keydown', function (event) {
            if (event.key === 'Escape') {
                menuToggle.focus();
                dismissMenu();
            }
        });
        document.addEventListener('click', function (event) {
            if (!menu.contains(event.target)) {
                dismissMenu();
            }
        });
        menu.querySelectorAll('.main-menu a').forEach(function (link) {
            link.addEventListener('click', dismissMenu);
            var target = document.getElementById(link.hash.slice(1));
            if (target && target.closest('[data-step-study-section]')) {
                link.parentElement.classList.add('step-study-menu-item');
            }
        });
        var links = Array.from(menu.querySelectorAll('.main-menu li'));
        links.sort(function (left, right) {
            var a = document.getElementById(left.querySelector('a').hash.slice(1));
            var b = document.getElementById(right.querySelector('a').hash.slice(1));
            return a && b ? (a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1) : 0;
        });
        links.forEach(function (item) { menu.querySelector('.main-menu').appendChild(item); });
    });
}());
