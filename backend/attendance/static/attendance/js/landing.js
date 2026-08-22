(function () {
    'use strict';

    var nav = document.getElementById('site-nav');
    var toggle = document.getElementById('nav-toggle');
    var navLinks = document.getElementById('nav-links');
    var reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

    /* ---------- Sticky navbar shadow ---------- */
    function onScroll() {
        if (!nav) return;
        if (window.scrollY > 8) {
            nav.classList.add('scrolled');
        } else {
            nav.classList.remove('scrolled');
        }
    }
    window.addEventListener('scroll', onScroll, { passive: true });
    onScroll();

    /* ---------- Mobile menu ---------- */
    function closeMenu() {
        if (!toggle) return;
        toggle.setAttribute('aria-expanded', 'false');
        toggle.classList.remove('active');
        if (navLinks) navLinks.classList.remove('open');
    }

    if (toggle && navLinks) {
        toggle.addEventListener('click', function () {
            var expanded = toggle.getAttribute('aria-expanded') === 'true';
            toggle.setAttribute('aria-expanded', String(!expanded));
            toggle.classList.toggle('active', !expanded);
            navLinks.classList.toggle('open', !expanded);
        });

        navLinks.addEventListener('click', function (e) {
            if (e.target.closest('a')) closeMenu();
        });

        document.addEventListener('keydown', function (e) {
            if (e.key === 'Escape') closeMenu();
        });

        window.addEventListener('resize', function () {
            if (window.innerWidth > 900) closeMenu();
        });
    }

    /* ---------- Active nav link on scroll ---------- */
    var sections = Array.prototype.map.call(
        document.querySelectorAll('main section[id]'),
        function (s) { return s; }
    );
    var navAnchors = Array.prototype.slice.call(navLinks ? navLinks.querySelectorAll('a') : []);

    if ('IntersectionObserver' in window && sections.length && navAnchors.length) {
        var io = new IntersectionObserver(function (entries) {
            entries.forEach(function (entry) {
                if (!entry.isIntersecting) return;
                navAnchors.forEach(function (a) {
                    a.classList.toggle('active', a.getAttribute('href') === '#' + entry.target.id);
                });
            });
        }, { rootMargin: '-40% 0px -55% 0px' });

        sections.forEach(function (s) { io.observe(s); });
    }

    /* ---------- Smooth scroll fallback ---------- */
    if (reduceMotion) {
        document.querySelectorAll('a[href^="#"]').forEach(function (a) {
            a.addEventListener('click', function (e) {
                var id = a.getAttribute('href');
                if (id.length < 2) return;
                var target = document.querySelector(id);
                if (!target) return;
                e.preventDefault();
                target.scrollIntoView();
            });
        });
    }

    /* ---------- Footer year ---------- */
    var yearEl = document.getElementById('footer-year');
    if (yearEl) yearEl.textContent = String(new Date().getFullYear());
})();
