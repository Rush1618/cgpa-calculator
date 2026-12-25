// CGPA Pro - Main UI Interactions
(function () {
    const root = document.documentElement;
    const savedTheme = localStorage.getItem('cgpa-theme') || 'light';
    root.setAttribute('data-theme', savedTheme);

    document.addEventListener('DOMContentLoaded', () => {
        // Theme toggle
        const themeBtn = document.getElementById('themeToggle');
        const syncThemeIcon = (theme) => {
            if (!themeBtn) return;
            const icon = themeBtn.querySelector('i');
            if (icon) {
                icon.className = theme === 'dark' ? 'fas fa-sun' : 'fas fa-moon';
            }
            themeBtn.title = theme === 'dark' ? 'Switch to Light Mode' : 'Switch to Dark Mode';
        };

        syncThemeIcon(root.getAttribute('data-theme'));

        if (themeBtn) {
            themeBtn.addEventListener('click', () => {
                const next = root.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
                root.setAttribute('data-theme', next);
                localStorage.setItem('cgpa-theme', next);
                syncThemeIcon(next);
            });
        }

        // Mobile navigation toggle
        const navToggle = document.getElementById('navToggle');
        const navLinks = document.getElementById('navLinks');
        if (navToggle && navLinks) {
            navToggle.addEventListener('click', () => {
                navLinks.classList.toggle('open');
                const icon = navToggle.querySelector('i');
                if (icon) {
                    icon.className = navLinks.classList.contains('open') ? 'fas fa-times' : 'fas fa-bars';
                }
            });
        }

        // Prevent accidental double-submits on POST forms
        document.querySelectorAll('form[method="post"], form[method="POST"]').forEach((form) => {
            form.addEventListener('submit', () => {
                const submitBtn = form.querySelector('button[type="submit"]:not([data-no-disable])');
                if (submitBtn && !submitBtn.disabled) {
                    setTimeout(() => {
                        submitBtn.disabled = true;
                        submitBtn.style.opacity = '0.75';
                    }, 50);
                }
            });
        });

        // Quick '/' shortcut to focus search inputs
        document.addEventListener('keydown', (e) => {
            if (e.key === '/' && !['INPUT', 'TEXTAREA', 'SELECT'].includes(document.activeElement.tagName)) {
                const search = document.querySelector('input[type="search"], input.search-input, input[placeholder*="Search" i]');
                if (search) {
                    e.preventDefault();
                    search.focus();
                }
            }
        });
    });
})();
