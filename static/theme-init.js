/* Applies the saved light / dark choice before the page paints (loaded in <head>, no inline script needed). */
try { var t = localStorage.getItem('rs-theme'); if (t === 'dark' || t === 'light') document.documentElement.setAttribute('data-bs-theme', t); } catch (e) { /* private mode */ }
