(() => {
  const MOBILE_MEDIA_QUERY = '(max-width: 1020px)';
  const OPEN_LABEL = 'Open navigation menu';
  const CLOSE_LABEL = 'Close navigation menu';

  const initHeaderNav = (header) => {
    const toggle = header.querySelector('[data-nav-toggle]');
    const nav = header.querySelector('[data-site-nav]');
    if (!toggle || !nav) return;

    const labelEl = toggle.querySelector('.nav-toggle-label');
    const mobileQuery = window.matchMedia(MOBILE_MEDIA_QUERY);

    const setOpen = (nextOpen, { returnFocus = false } = {}) => {
      const isOpen = Boolean(nextOpen) && mobileQuery.matches;
      header.dataset.navOpen = isOpen ? 'true' : 'false';
      toggle.setAttribute('aria-expanded', isOpen ? 'true' : 'false');
      toggle.setAttribute('aria-label', isOpen ? CLOSE_LABEL : OPEN_LABEL);
      if (labelEl) {
        labelEl.textContent = isOpen ? 'Close' : 'Menu';
      }
      if (!isOpen && returnFocus) {
        toggle.focus();
      }
    };

    toggle.addEventListener('click', () => {
      const currentlyOpen = header.dataset.navOpen === 'true';
      setOpen(!currentlyOpen);
    });

    document.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape' || header.dataset.navOpen !== 'true') return;
      event.preventDefault();
      setOpen(false, { returnFocus: true });
    });

    document.addEventListener('click', (event) => {
      if (header.dataset.navOpen !== 'true') return;
      if (header.contains(event.target)) return;
      setOpen(false);
    });

    document.addEventListener('focusin', (event) => {
      if (header.dataset.navOpen !== 'true') return;
      if (header.contains(event.target)) return;
      setOpen(false);
    });

    nav.addEventListener('click', (event) => {
      if (header.dataset.navOpen !== 'true') return;
      const target = event.target;
      if (target instanceof Element && target.closest('a[href]')) {
        setOpen(false);
      }
    });

    const handleViewportChange = (event) => {
      if (!event.matches && header.dataset.navOpen === 'true') {
        setOpen(false);
      }
    };

    if (typeof mobileQuery.addEventListener === 'function') {
      mobileQuery.addEventListener('change', handleViewportChange);
    } else if (typeof mobileQuery.addListener === 'function') {
      mobileQuery.addListener(handleViewportChange);
    }

    setOpen(false);
    header.dataset.navEnhanced = 'true';
  };

  document.querySelectorAll('[data-nav-root]').forEach(initHeaderNav);
})();
