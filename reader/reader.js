/* NOVEL Reader — loads any book built by pipeline/build.py.
 *
 * URL:  reader/?book=<book-id>#<entry-id>/<target-id>
 *       e.g. ?book=practical-viewing-of-the-optic-disc#ch03/papilledema
 *
 * Accessibility (WCAG 2.1 AA) is built in rather than added on: real links and
 * buttons throughout, disclosure state on every expandable item, labelled
 * fields, results and changes announced in a status region, a skip link, a
 * page title per entry, and focus moved to the new text after navigation.
 */
(function () {
  'use strict';

  var CFG = Object.assign({
    booksPath: '../books/',
    homeUrl: 'https://novel.utah.edu/',
    libraryUrl: '../',
    search: null            // { endpoint: '/library/api/search' } for MeiliSearch (docs/08-server.md)
  }, window.NOVEL_CONFIG || {});

  var STORE_KEY = 'novel_reader_v4';
  var FONT_SIZES = [14, 16, 18, 20, 22, 24, 26];
  var FONT_DEFAULT = 18;

  var $ = function (sel, root) { return (root || document).querySelector(sel); };
  var $$ = function (sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); };

  var state = {
    bookId: null, book: null, base: '', entries: [], byId: {},
    current: null, headings: [], searchIndex: null,
    figures: [], figIndex: 0, lightboxOpener: null,
    marks: [], markIndex: -1, lastQuery: ''
  };

  // ── Storage ──────────────────────────────────────────────────────────────
  function load() { try { return JSON.parse(localStorage.getItem(STORE_KEY) || '{}'); } catch (e) { return {}; } }
  function save(d) { try { localStorage.setItem(STORE_KEY, JSON.stringify(d)); } catch (e) { /* private mode */ } }
  function settings() { return load().settings || {}; }
  function setSetting(k, v) { var d = load(); d.settings = d.settings || {}; d.settings[k] = v; save(d); }
  function bookData() { var d = load(); return ((d.books || {})[state.bookId]) || {}; }
  function setBookData(k, v) {
    var d = load(); d.books = d.books || {}; d.books[state.bookId] = d.books[state.bookId] || {};
    d.books[state.bookId][k] = v; save(d);
  }

  // ── Small helpers ────────────────────────────────────────────────────────
  var statusTimer;
  function announce(msg) {
    var el = $('#status');
    el.textContent = '';
    clearTimeout(statusTimer);
    statusTimer = setTimeout(function () { el.textContent = msg; }, 60);
  }
  function el(tag, attrs, text) {
    var n = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      if (k === 'class') n.className = attrs[k];
      else if (attrs[k] !== null && attrs[k] !== undefined) n.setAttribute(k, attrs[k]);
    });
    if (text !== undefined) n.textContent = text;
    return n;
  }
  function entryLabel(e) {
    return (e.kind === 'chapter' && typeof e.num === 'number') ? e.num + '. ' + e.title : e.title;
  }
  function isSmallScreen() { return window.matchMedia('(max-width: 900px)').matches; }
  function escapeRegex(s) { return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'); }

  // ── Routing: #entry or #entry/target ─────────────────────────────────────
  function parseHash() {
    var h = decodeURIComponent((location.hash || '').replace(/^#/, ''));
    if (!h) return null;
    var i = h.indexOf('/');
    var entry = i < 0 ? h : h.slice(0, i);
    var target = i < 0 ? null : h.slice(i + 1);
    return state.byId[entry] ? { entry: entry, target: target } : null;
  }
  function routeHash(entry, target) { return '#' + encodeURIComponent(entry) + (target ? '/' + encodeURIComponent(target) : ''); }

  // ── Start ────────────────────────────────────────────────────────────────
  function init() {
    var params = new URLSearchParams(location.search);
    state.bookId = params.get('book');
    $('#library-link').setAttribute('href', CFG.libraryUrl);
    $('#home-link').setAttribute('href', CFG.homeUrl);
    applySidebarCollapsed(!!settings().sidebarCollapsed, false);
    applyTheme(settings().theme || document.documentElement.getAttribute('data-theme') || 'light', false);
    applyFont(settings().font || FONT_DEFAULT, false);
    wireEvents();

    if (!state.bookId || !/^[a-z0-9][a-z0-9-]*$/.test(state.bookId)) {
      showMessage('No book selected.', 'Choose a book in the library.');
      return;
    }
    state.base = CFG.booksPath + state.bookId + '/';
    fetch(state.base + 'book.json').then(function (r) {
      if (!r.ok) throw new Error(r.status);
      return r.json();
    }).then(function (manifest) {
      state.book = manifest.book;
      state.entries = manifest.entries;
      state.sections = manifest.sections || [];
      state.entries.forEach(function (e) { state.byId[e.id] = e; });
      document.documentElement.lang = state.book.language || 'en';
      $('#book-title').textContent = state.book.title;
      if (state.book.edition) {
        var ed = String(state.book.edition);
        $('#book-title').appendChild(el('span', { class: 'brand-edition' }, /ed\.?$|edition/i.test(ed) ? ed : ed + ' ed.'));
      }
      $('#sidebar-footer').textContent = state.book.copyright || '';
      buildNav('');
      var route = parseHash();
      var last = bookData().last;
      // ?q= comes from a library search result: highlight those words in the text opened
      var fromSearch = params.get('q');
      if (fromSearch) {
        params.delete('q');
        try { history.replaceState(null, '', location.pathname + '?' + params.toString() + location.hash); } catch (e) { /* old browser */ }
      }
      if (route && fromSearch) {
        $('#search-input').value = fromSearch;
        state.lastQuery = fromSearch;
        var opened = openRoute(route, true);
        if (opened) opened.then(function () { highlightInContent(fromSearch); });
      } else if (route) openRoute(route, false);
      else if (last && state.byId[last.entry]) openRoute({ entry: last.entry, target: last.target }, false, true);
      else openRoute({ entry: firstReadable().id, target: null }, false);
    }).catch(function () {
      showMessage('This book could not be loaded.', 'Check the address, or choose a book in the library.');
    });
  }

  function firstReadable() {
    return state.entries.find(function (e) { return e.kind === 'chapter'; }) || state.entries[0];
  }

  function showMessage(title, text) {
    var area = $('#content-area');
    area.innerHTML = '';
    var h = el('h1', {}, title);
    var p = el('p', {});
    p.appendChild(document.createTextNode(text + ' '));
    p.appendChild(el('a', { href: CFG.libraryUrl }, 'Go to the library'));
    area.appendChild(h); area.appendChild(p);
    document.title = title + ' — NOVEL Reader';
  }

  // ── Navigation tree ──────────────────────────────────────────────────────
  var navUid = 0;
  function disclosure(label, controlsId, expanded) {
    var b = el('button', { type: 'button', class: 'disclosure', 'aria-expanded': String(!!expanded), 'aria-controls': controlsId });
    b.appendChild(el('span', { class: 'chevron', 'aria-hidden': 'true' }));
    b.appendChild(el('span', { class: 'sr-only' }, label));
    return b;
  }

  function headingTree(entry, filterLower) {
    // sections (H2) with their subsections (H3) folded underneath, as in the print contents
    var groups = [];
    entry.headings.filter(function (h) { return h.level <= 3; }).forEach(function (h) {
      if (h.level === 2 || !groups.length) groups.push({ h: h, kids: [] });
      else groups[groups.length - 1].kids.push(h);
    });
    var hit = function (h) { return h.text.toLowerCase().indexOf(filterLower) >= 0; };
    var ul = el('ul', { class: 'nav-headings', id: 'nav-h-' + (++navUid) });
    groups.forEach(function (g) {
      var kids = filterLower ? g.kids.filter(hit) : g.kids;
      if (filterLower && !hit(g.h) && !kids.length) return;
      var li = el('li', { class: 'nav-h' });
      var row = el('div', { class: 'nav-h-row' });
      row.appendChild(el('a', { href: routeHash(entry.id, g.h.id), 'data-entry': entry.id, 'data-target': g.h.id }, g.h.text));
      li.appendChild(row);
      if (kids.length) {
        var sub = el('ul', { class: 'nav-sub', id: 'nav-h-' + (++navUid) });
        kids.forEach(function (k) {
          var kli = el('li', { class: 'nav-h nav-h3' });
          kli.appendChild(el('a', { href: routeHash(entry.id, k.id), 'data-entry': entry.id, 'data-target': k.id }, k.text));
          sub.appendChild(kli);
        });
        var open = !!filterLower;
        sub.hidden = !open;
        row.appendChild(disclosure('Subsections of ' + g.h.text, sub.id, open));
        li.appendChild(sub);
      }
      ul.appendChild(li);
    });
    return ul.children.length ? ul : null;
  }

  function entryLink(entry) {
    var a = el('a', { href: routeHash(entry.id), 'data-entry': entry.id, class: 'nav-entry-link' });
    if (entry.kind === 'chapter' && typeof entry.num === 'number') {
      var num = el('span', { class: 'nav-num' });
      num.appendChild(el('span', { class: 'sr-only' }, 'Chapter '));
      num.appendChild(document.createTextNode(String(entry.num)));
      num.appendChild(el('span', { class: 'sr-only' }, ': '));
      a.appendChild(num);
    }
    a.appendChild(el('span', { class: 'nav-title' }, entry.title));
    return a;
  }

  function entryItem(entry, filterLower) {
    var titleMatch = !filterLower || entry.title.toLowerCase().indexOf(filterLower) >= 0;
    var tree = headingTree(entry, titleMatch ? '' : filterLower);
    if (filterLower && !titleMatch && !tree) return null;
    var li = el('li', { class: 'nav-entry', 'data-entry': entry.id });
    var row = el('div', { class: 'nav-entry-row' });
    var a = entryLink(entry);
    if (state.current === entry.id) a.setAttribute('aria-current', 'page');
    row.appendChild(a);
    if (tree) {
      var open = !!filterLower && !titleMatch || (!filterLower && state.current === entry.id);
      tree.hidden = !open;
      row.appendChild(disclosure('Sections of ' + entryLabel(entry), tree.id, open));
    }
    li.appendChild(row);
    if (tree) li.appendChild(tree);
    return li;
  }

  function buildNav(filter) {
    var root = $('#nav-tree');
    var f = (filter || '').trim().toLowerCase();
    root.innerHTML = '';
    var count = 0;
    var inSection = {};
    (state.sections || []).forEach(function (s) {
      if (s.intro_id) inSection[s.intro_id] = true;
      s.chapter_ids.forEach(function (id) { inSection[id] = true; });
    });

    function addEntries(list, ids) {
      ids.forEach(function (id) {
        var e = state.byId[id];
        if (!e) return;
        var item = entryItem(e, f);
        if (item) { list.appendChild(item); count++; }
      });
    }

    var before = state.entries.filter(function (e) { return !inSection[e.id] && e.kind === 'front_matter'; }).map(function (e) { return e.id; });
    var loose = state.entries.filter(function (e) { return !inSection[e.id] && e.kind === 'chapter'; }).map(function (e) { return e.id; });
    var after = state.entries.filter(function (e) { return !inSection[e.id] && e.kind === 'back_matter'; }).map(function (e) { return e.id; });

    addEntries(root, before);
    (state.sections || []).forEach(function (s) {
      var ids = (s.intro_id ? [s.intro_id] : []).concat(s.chapter_ids);
      var ul = el('ul', { class: 'nav-section-list', id: 'nav-s-' + (++navUid) });
      addEntries(ul, ids);
      if (!ul.children.length) return;
      var li = el('li', { class: 'nav-section' });
      var head = el('div', { class: 'nav-section-row' });
      var hasCurrent = ids.indexOf(state.current) >= 0;
      var open = !!f || hasCurrent || !state.current;
      var stitle = el('span', { class: 'nav-section-title', id: ul.id + '-t' });
      if (s.num) stitle.appendChild(el('span', { class: 'nav-section-num' }, 'Section ' + s.num + ': '));
      stitle.appendChild(document.createTextNode(s.title));
      head.appendChild(stitle);
      var btn = disclosure('Chapters in section ' + (s.num || '') + ', ' + s.title, ul.id, open);
      head.appendChild(btn);
      ul.hidden = !open;
      li.appendChild(head); li.appendChild(ul);
      root.appendChild(li);
    });
    addEntries(root, loose);
    addEntries(root, after);
    updateCollapseAll();
    if (f) announce(count ? count + (count === 1 ? ' entry matches' : ' entries match') + ' “' + filter.trim() + '”.' : 'Nothing in the contents matches “' + filter.trim() + '”.');
  }

  function markNavCurrent() {
    $$('#nav-tree a[aria-current]').forEach(function (a) { a.removeAttribute('aria-current'); });
    var a = $('#nav-tree a.nav-entry-link[data-entry="' + state.current + '"]');
    if (a) {
      a.setAttribute('aria-current', 'page');
      var li = a.closest('.nav-entry');
      var btn = li && $('.disclosure', li);
      if (btn) setExpanded(btn, true);
      var sec = a.closest('.nav-section');
      var sbtn = sec && $('.nav-section-row .disclosure', sec);
      if (sbtn) setExpanded(sbtn, true);
    }
  }

  function setExpanded(btn, open) {
    btn.setAttribute('aria-expanded', String(open));
    var target = document.getElementById(btn.getAttribute('aria-controls'));
    if (target) target.hidden = !open;
    if (btn.closest('#nav-tree')) updateCollapseAll();
  }

  // "Collapse all" while anything is open, "Expand all" once everything is closed
  function anyExpanded() { return !!$('#nav-tree .disclosure[aria-expanded="true"]'); }
  function updateCollapseAll() {
    var b = $('#collapse-all');
    if (b) b.textContent = anyExpanded() ? 'Collapse all' : 'Expand all';
  }

  // ── Loading an entry ─────────────────────────────────────────────────────
  function openRoute(route, userAction, fromLastPosition) {
    var entry = state.byId[route.entry];
    if (!entry) return;
    var p = state.current === entry.id ? Promise.resolve() : loadEntry(entry);
    return p.then(function () {
      if (route.target) goToTarget(route.target, userAction);
      else {
        window.scrollTo(0, 0);
        if (userAction) focusHeading();
      }
      if (fromLastPosition) announce('Returned to where you left off: ' + entryLabel(entry) + '.');
      saveLast(route.target);
    });
  }

  function loadEntry(entry) {
    var area = $('#content-area');
    area.setAttribute('aria-busy', 'true');
    clearHighlights();
    return fetch(state.base + entry.file).then(function (r) {
      if (!r.ok) throw new Error(r.status);
      return r.text();
    }).then(function (html) {
      area.innerHTML = html;
      var chapterBase = state.base + 'chapters/' + entry.id + '/';
      $$('img', area).forEach(function (img) {
        var src = img.getAttribute('src');
        if (src && !/^(https?:|\/|data:)/.test(src)) img.setAttribute('src', chapterBase + src);
      });
      // in-text links (#ref-12, #fig-1-7) become routes within this entry
      $$('a[href^="#"]', area).forEach(function (a) {
        var id = a.getAttribute('href').slice(1);
        if (id) a.setAttribute('href', routeHash(entry.id, id));
      });
      state.current = entry.id;
      state.headings = $$('h2[id], h3[id], h4[id]', area);
      addHeadingLinks(area);
      setupFigures(area);
      document.title = entryLabel(entry) + ' — ' + state.book.title;
      $('#meta-entry').textContent = metaLabel(entry);
      setMetaSection(entry.kind === 'chapter' ? entry.title : '');
      markNavCurrent();
      updateBookmarkButton();
      area.removeAttribute('aria-busy');
    }).catch(function () {
      area.removeAttribute('aria-busy');
      area.innerHTML = '';
      area.appendChild(el('h1', {}, 'This part of the book could not be loaded.'));
      area.appendChild(el('p', {}, 'Check your connection and try again.'));
    });
  }

  function focusHeading() {
    var h1 = $('#content-area h1');
    if (h1) { h1.setAttribute('tabindex', '-1'); h1.focus({ preventScroll: true }); }
  }

  function goToTarget(id, userAction) {
    var t = document.getElementById(id);
    if (!t || !$('#content-area').contains(t)) { window.scrollTo(0, 0); if (userAction) focusHeading(); return; }
    t.scrollIntoView({ block: 'start' });
    if (userAction) {
      var focusable = t.matches('a[href], button, [tabindex]') ? t : null;
      // a reference anchor sits inside its list item: focus the item so it's read out
      if (!focusable && t.classList.contains('ref-anchor') && t.parentElement) t = t.parentElement;
      if (!t.hasAttribute('tabindex')) t.setAttribute('tabindex', '-1');
      t.focus({ preventScroll: true });
    }
  }

  function saveLast(target) {
    setBookData('last', { entry: state.current, target: target || null });
  }

  // ── Heading links ────────────────────────────────────────────────────────
  function addHeadingLinks(area) {
    $$('h2[id], h3[id], h4[id]', area).forEach(function (h) {
      var b = el('button', { type: 'button', class: 'heading-link', 'data-target': h.id });
      var icon = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
      icon.setAttribute('viewBox', '0 0 24 24'); icon.setAttribute('width', '16'); icon.setAttribute('height', '16');
      icon.setAttribute('aria-hidden', 'true'); icon.setAttribute('focusable', 'false');
      icon.innerHTML = '<path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>';
      b.appendChild(icon);
      b.appendChild(el('span', { class: 'sr-only' }, 'Copy link to section: ' + h.textContent.trim()));
      // beside the heading, not inside it, so the heading's own name stays clean
      var wrap = el('div', { class: 'heading-wrap heading-wrap-' + h.tagName.toLowerCase() });
      h.parentNode.insertBefore(wrap, h);
      wrap.appendChild(h);
      wrap.appendChild(b);
    });
  }
  function copyLink(target) {
    var url = location.origin + location.pathname + location.search + routeHash(state.current, target);
    var done = function () { announce('Link copied.'); };
    if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(url).then(done, function () { fallbackCopy(url); });
    else fallbackCopy(url);
  }
  function fallbackCopy(text) {
    var t = el('textarea', { 'aria-hidden': 'true', class: 'offscreen' });
    t.value = text; document.body.appendChild(t); t.select();
    try { document.execCommand('copy'); announce('Link copied.'); } catch (e) { announce('Could not copy the link.'); }
    t.remove();
  }

  // ── Figures and the lightbox ─────────────────────────────────────────────
  function setupFigures(area) {
    state.figures = [];
    $$('figure .figure-images img', area).forEach(function (img) {
      if (img.getAttribute('role') === 'presentation') return;
      var idx = state.figures.length;
      state.figures.push(img);
      var b = el('button', { type: 'button', class: 'figure-zoom', 'data-index': idx });
      img.parentNode.insertBefore(b, img);
      b.appendChild(img);
      b.appendChild(el('span', { class: 'sr-only' }, 'Enlarge image'));
    });
  }
  function openLightbox(idx, opener) {
    var dlg = $('#lightbox');
    state.figIndex = idx;
    state.lightboxOpener = opener;
    showFigure();
    if (typeof dlg.showModal === 'function') dlg.showModal(); else dlg.setAttribute('open', '');
    $('#lightbox-close').focus();
  }
  function showFigure() {
    var img = state.figures[state.figIndex];
    var fig = img.closest('figure');
    var cap = fig && fig.querySelector('figcaption');
    var big = $('#lightbox-img');
    big.src = img.currentSrc || img.src;
    big.alt = img.alt;
    $('#lightbox-caption').innerHTML = '';
    if (cap) $('#lightbox-caption').appendChild(cap.cloneNode(true));
    else $('#lightbox-caption').appendChild(el('p', {}, img.alt));
    $('#lightbox-count').textContent = 'Image ' + (state.figIndex + 1) + ' of ' + state.figures.length;
    $('#lightbox-prev').disabled = state.figIndex === 0;
    $('#lightbox-next').disabled = state.figIndex === state.figures.length - 1;
  }
  function stepLightbox(d) {
    var n = state.figIndex + d;
    if (n < 0 || n >= state.figures.length) return;
    state.figIndex = n; showFigure();
    announce('Image ' + (n + 1) + ' of ' + state.figures.length + '.');
  }
  function closeLightbox() {
    var dlg = $('#lightbox');
    if (dlg.open) { if (typeof dlg.close === 'function') dlg.close(); else dlg.removeAttribute('open'); }
  }

  // ── Where am I: current section and reading progress ─────────────────────
  function metaLabel(entry) {
    return (entry.kind === 'chapter' && typeof entry.num === 'number') ? 'Chapter ' + entry.num : entry.title;
  }
  function setMetaSection(text) {
    $('#meta-section').textContent = text || '';
    $('#meta-dot').hidden = !text;
  }
  function currentHeading() {
    var top = $('.entry-bar').getBoundingClientRect().bottom + 24, cur = null;
    for (var i = 0; i < state.headings.length; i++) {
      if (state.headings[i].getBoundingClientRect().top - top <= 0) cur = state.headings[i]; else break;
    }
    return cur;
  }
  var ticking = false;
  function onScroll() {
    if (ticking) return;
    ticking = true;
    requestAnimationFrame(function () {
      ticking = false;
      var doc = document.documentElement;
      var max = doc.scrollHeight - doc.clientHeight;
      $('#progress-bar').style.width = (max > 0 ? Math.min(100, (doc.scrollTop / max) * 100) : 0) + '%';
      var cur = currentHeading();
      var entryNow = state.byId[state.current];
      setMetaSection(cur ? cur.textContent.trim() : (entryNow && entryNow.kind === 'chapter' ? entryNow.title : ''));
      $$('#nav-tree .nav-h a.is-here').forEach(function (a) { a.classList.remove('is-here'); a.removeAttribute('aria-current'); });
      if (cur) {
        var a = $('#nav-tree .nav-h a[data-entry="' + state.current + '"][data-target="' + cur.id + '"]');
        if (a) {
          a.classList.add('is-here'); a.setAttribute('aria-current', 'location');
          var sub = a.closest('.nav-sub');
          var sbtn = sub && sub.parentNode.querySelector('.nav-h-row .disclosure');
          if (sbtn && sub.hidden) setExpanded(sbtn, true);
        }
      }
      state.here = cur ? cur.id : null;
      updateBookmarkButton();
      clearTimeout(state.saveTimer);
      state.saveTimer = setTimeout(function () { if (state.current) saveLast(state.here); }, 800);
    });
  }

  // ── Bookmarks ────────────────────────────────────────────────────────────
  function bookmarks() { return bookData().bookmarks || []; }
  function isBookmarked() {
    return bookmarks().some(function (b) { return b.entry === state.current && (b.target || null) === (state.here || null); });
  }
  function updateBookmarkButton() {
    var btn = $('#bookmark-here');
    btn.setAttribute('aria-pressed', String(isBookmarked()));
  }
  function toggleBookmark() {
    if (!state.current) return;
    var list = bookmarks();
    var curH = currentHeading();
    state.here = curH ? curH.id : null;      // where the reader is now, not at the last scroll update
    var here = state.here;
    var i = list.findIndex(function (b) { return b.entry === state.current && (b.target || null) === here; });
    var entry = state.byId[state.current];
    var heading = here && document.getElementById(here);
    var label = entryLabel(entry) + (heading ? ' › ' + heading.textContent.trim() : '');
    if (i >= 0) { list.splice(i, 1); announce('Bookmark removed: ' + label + '.'); }
    else { list.push({ entry: state.current, target: here, label: label, saved: Date.now() }); announce('Bookmarked: ' + label + '.'); }
    setBookData('bookmarks', list);
    updateBookmarkButton();
    renderBookmarks();
  }
  function renderBookmarks() {
    var ul = $('#bookmarks-list');
    ul.innerHTML = '';
    var list = bookmarks();
    $('#bookmarks-empty').hidden = list.length > 0;
    list.forEach(function (b, i) {
      var li = el('li', {});
      li.appendChild(el('a', { href: routeHash(b.entry, b.target), class: 'bookmark-link' }, b.label));
      var rm = el('button', { type: 'button', class: 'text-btn bookmark-remove', 'data-index': i });
      rm.appendChild(el('span', { 'aria-hidden': 'true' }, 'Remove'));
      rm.appendChild(el('span', { class: 'sr-only' }, 'Remove bookmark: ' + b.label));
      li.appendChild(rm);
      ul.appendChild(li);
    });
  }
  function setBookmarksOpen(open) {
    var panel = $('#bookmarks-panel');
    panel.hidden = !open;
    $('#bookmarks-btn').setAttribute('aria-expanded', String(open));
    if (open) { renderBookmarks(); $('#bookmarks-title').setAttribute('tabindex', '-1'); $('#bookmarks-title').focus(); }
  }

  // ── Search ───────────────────────────────────────────────────────────────
  var searchTimer, searchToken = 0, busyTimer, slowTimer;
  // A spinner in the search box while a search runs: shown only if it takes more than a
  // moment (no flicker), and announced only if it's slow (no chatter for quick searches).
  function setSearching(on) {
    var form = $('#search-form');
    clearTimeout(busyTimer); clearTimeout(slowTimer);
    if (on) {
      busyTimer = setTimeout(function () { form.classList.add('is-searching'); form.setAttribute('aria-busy', 'true'); }, 150);
      slowTimer = setTimeout(function () { announce('Searching…'); }, 1200);
    } else {
      form.classList.remove('is-searching');
      form.removeAttribute('aria-busy');
    }
  }
  function runSearch(query, fromTyping) {
    clearTimeout(searchTimer);
    var token = ++searchToken;          // results from an older search are ignored
    var q = query.trim();
    if (q.length < 2) { setSearching(false); if (!fromTyping) announce('Type at least two characters to search.'); closeResults(false); return; }
    state.lastQuery = q;
    setSearching(true);
    var done = function (hits) { if (token === searchToken) { setSearching(false); showResults(q, hits, fromTyping); } };
    var failed = function () {
      if (token !== searchToken) return;
      setSearching(false);
      announce('Search isn’t available right now. Please try again in a moment.');
    };
    if (CFG.search && CFG.search.endpoint) {
      remoteSearch(q).then(done).catch(function () { localSearch(q).then(done).catch(failed); });
    } else {
      localSearch(q).then(done).catch(failed);
    }
  }

  function remoteSearch(q) {
    var s = CFG.search;
    var headers = { 'Content-Type': 'application/json' };
    if (s.key) headers.Authorization = 'Bearer ' + s.key;
    var url = s.endpoint.replace(/\/$/, '') + (s.index ? '/indexes/' + s.index + '/search' : '');
    return fetch(url, {
      method: 'POST', headers: headers,
      body: JSON.stringify({ q: q, limit: 40, filter: 'book = "' + state.bookId + '"',
        attributesToCrop: ['text'], cropLength: 28, attributesToHighlight: [] })
    }).then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
      .then(function (data) {
        return (data.hits || []).map(function (h) {
          return { entry: h.entry, entryTitle: h.entryTitle, headingId: h.headingId, headingText: h.headingText,
                   page: h.page, snippet: (h._formatted && h._formatted.text) || h.text.slice(0, 200) };
        });
      });
  }

  function localSearch(q) {
    var ready = state.searchIndex ? Promise.resolve(state.searchIndex)
      : fetch(state.base + 'search-index.json').then(function (r) { return r.json(); }).then(function (d) { state.searchIndex = d; return d; });
    return ready.then(function (records) {
      var terms = q.toLowerCase().split(/\s+/).filter(Boolean);
      var hits = [];
      records.forEach(function (r) {
        var text = r.text.toLowerCase(), head = (r.headingText || '').toLowerCase(), title = (r.entryTitle || '').toLowerCase();
        var score = 0;
        for (var i = 0; i < terms.length; i++) {
          var t = terms[i];
          var inText = text.split(t).length - 1;
          var inHead = head.indexOf(t) >= 0, inTitle = title.indexOf(t) >= 0;
          if (!inText && !inHead && !inTitle) return;
          score += inText + (inHead ? 20 : 0) + (inTitle ? 8 : 0);
        }
        if (text.indexOf(q.toLowerCase()) >= 0) score += 15;
        var at = Math.max(0, text.indexOf(terms[0]) - 80);
        var snippet = (at > 0 ? '…' : '') + r.text.slice(at, at + 220) + (at + 220 < r.text.length ? '…' : '');
        hits.push({ entry: r.entry, entryTitle: r.entryTitle, headingId: r.headingId, headingText: r.headingText,
                    page: r.page, snippet: snippet, score: score });
      });
      hits.sort(function (a, b) { return b.score - a.score; });
      return hits.slice(0, 40);
    });
  }

  function showResults(q, hits, fromTyping) {
    var box = $('#search-results'), ol = $('#search-results-list');
    ol.innerHTML = '';
    var title = hits.length ? hits.length + (hits.length === 40 ? '+' : '') + ' results for “' + q + '”' : 'No results for “' + q + '”';
    $('#search-results-title').textContent = title;
    hits.forEach(function (h) {
      var li = el('li', {});
      var e = state.byId[h.entry];
      var a = el('a', { href: routeHash(h.entry, h.headingId), class: 'result-link', 'data-query': q });
      a.appendChild(el('span', { class: 'result-where' }, (e ? entryLabel(e) : h.entryTitle) + (h.headingText && h.headingText !== h.entryTitle ? ' › ' + h.headingText : '')));
      li.appendChild(a);
      var meta = el('p', { class: 'result-snippet' });
      meta.appendChild(markTerms(h.snippet.replace(/<\/?[^>]+>/g, ''), q));
      li.appendChild(meta);
      if (h.page) li.appendChild(el('p', { class: 'result-page' }, 'Page ' + h.page));
      ol.appendChild(li);
    });
    box.hidden = false;
    announce(title + (hits.length ? '. The results follow the search box.' : '.'));
  }

  function markTerms(text, q) {
    var frag = document.createDocumentFragment();
    var terms = q.split(/\s+/).filter(function (t) { return t.length > 1; }).map(escapeRegex);
    if (!terms.length) { frag.appendChild(document.createTextNode(text)); return frag; }
    var re = new RegExp('(' + terms.join('|') + ')', 'ig');
    text.split(re).forEach(function (part, i) {
      if (i % 2) frag.appendChild(el('mark', {}, part)); else if (part) frag.appendChild(document.createTextNode(part));
    });
    return frag;
  }

  function closeResults(returnFocus) {
    clearTimeout(searchTimer);
    searchToken++;                      // a search still running won't reopen the results
    $('#search-results').hidden = true;
    if (returnFocus) $('#search-input').focus();
  }

  // Highlight the search terms in the text that was opened from a result
  function highlightInContent(q) {
    clearHighlights();
    var terms = q.split(/\s+/).filter(function (t) { return t.length > 1; }).map(escapeRegex);
    if (!terms.length) return;
    var re = new RegExp(terms.join('|'), 'ig');
    var area = $('#content-area');
    var walker = document.createTreeWalker(area, NodeFilter.SHOW_TEXT, {
      acceptNode: function (n) {
        if (!n.nodeValue.trim()) return NodeFilter.FILTER_REJECT;
        if (n.parentNode.closest('script, style, mark, button, .sr-only')) return NodeFilter.FILTER_REJECT;
        return NodeFilter.FILTER_ACCEPT;
      }
    });
    var nodes = [];
    while (walker.nextNode()) nodes.push(walker.currentNode);
    nodes.forEach(function (node) {
      var text = node.nodeValue;
      re.lastIndex = 0;
      if (!re.test(text)) return;
      re.lastIndex = 0;
      var frag = document.createDocumentFragment(), last = 0, m;
      while ((m = re.exec(text))) {
        if (m.index > last) frag.appendChild(document.createTextNode(text.slice(last, m.index)));
        var mk = el('mark', { class: 'hit' }, m[0]);
        frag.appendChild(mk); state.marks.push(mk);
        last = m.index + m[0].length;
      }
      if (last < text.length) frag.appendChild(document.createTextNode(text.slice(last)));
      node.parentNode.replaceChild(frag, node);
    });
    if (state.marks.length) {
      $('#match-bar').hidden = false;
      // start at the first match after the place the result opened
      var start = 0, view = window.innerHeight * 0.1;
      for (var i = 0; i < state.marks.length; i++) { if (state.marks[i].getBoundingClientRect().top >= view - 5) { start = i; break; } }
      showMatch(start, false);
    }
  }
  function showMatch(i, scroll) {
    if (!state.marks.length) return;
    if (state.markIndex >= 0 && state.marks[state.markIndex]) state.marks[state.markIndex].classList.remove('current');
    state.markIndex = (i + state.marks.length) % state.marks.length;
    var m = state.marks[state.markIndex];
    m.classList.add('current');
    if (scroll !== false) m.scrollIntoView({ block: 'center' });
    var msg = 'Match ' + (state.markIndex + 1) + ' of ' + state.marks.length;
    $('#match-info').textContent = msg;
    if (scroll !== false) announce(msg + '.');
  }
  function clearHighlights() {
    state.marks.forEach(function (m) {
      var p = m.parentNode; if (!p) return;
      p.replaceChild(document.createTextNode(m.textContent), m); p.normalize();
    });
    state.marks = []; state.markIndex = -1;
    $('#match-bar').hidden = true;
  }

  // ── Settings ─────────────────────────────────────────────────────────────
  function applyTheme(theme, persist) {
    document.documentElement.setAttribute('data-theme', theme);
    $('#theme-btn').setAttribute('aria-pressed', String(theme === 'dark'));
    if (persist) { setSetting('theme', theme); announce(theme === 'dark' ? 'Dark mode on.' : 'Dark mode off.'); }
  }
  function applyFont(px, persist) {
    document.documentElement.style.setProperty('--content-font-size', px + 'px');
    $('#font-smaller').disabled = px <= FONT_SIZES[0];
    $('#font-larger').disabled = px >= FONT_SIZES[FONT_SIZES.length - 1];
    if (persist) { setSetting('font', px); announce('Text size ' + px + ' pixels.'); }
  }
  function stepFont(d) {
    var cur = settings().font || FONT_DEFAULT;
    var i = FONT_SIZES.indexOf(cur); if (i < 0) i = FONT_SIZES.indexOf(FONT_DEFAULT);
    var n = Math.max(0, Math.min(FONT_SIZES.length - 1, i + d));
    applyFont(FONT_SIZES[n], true);
  }

  // ── The contents panel: collapsible on wide screens, slide-in on small ones ─
  function applySidebarCollapsed(collapsed, persist) {
    document.body.classList.toggle('sidebar-collapsed', collapsed);
    if (persist) {
      setSetting('sidebarCollapsed', collapsed);
      announce(collapsed ? 'Contents hidden.' : 'Contents shown.');
    }
    syncMenuButton();
  }
  function syncMenuButton() {
    var open = isSmallScreen() ? document.body.classList.contains('sidebar-open')
                               : !document.body.classList.contains('sidebar-collapsed');
    $('#menu-btn').setAttribute('aria-expanded', String(open));
  }

  function setSidebarOpen(open, returnFocus) {
    document.body.classList.toggle('sidebar-open', open);
    syncMenuButton();
    $('#sidebar-overlay').hidden = !open;
    // the panel becomes visible as it slides in; focus it once it can take focus
    if (open) setTimeout(function () { $('#nav-filter').focus(); }, 60);
    else if (returnFocus) $('#menu-btn').focus();
  }

  // ── Events ───────────────────────────────────────────────────────────────
  function wireEvents() {
    $('#skip-link').addEventListener('click', function (e) {
      e.preventDefault();
      var h1 = $('#content-area h1');
      var t = h1 || $('#content-area');
      if (!t.hasAttribute('tabindex')) t.setAttribute('tabindex', '-1');
      t.focus();
    });

    window.addEventListener('hashchange', function () {
      var r = parseHash();
      if (r) openRoute(r, true);
    });

    // Links within the reader: handle routing ourselves so focus moves to the
    // new text even when the address doesn't change (same link clicked twice)
    document.addEventListener('click', function (e) {
      var a = e.target.closest('a[href^="#"]');
      if (a && !e.ctrlKey && !e.metaKey && !e.shiftKey && a.id !== 'skip-link') {
        var href = a.getAttribute('href');
        var parts = decodeURIComponent(href.slice(1)).split('/');
        if (state.byId[parts[0]]) {
          e.preventDefault();
          var route = { entry: parts[0], target: parts[1] || null };
          var q = a.getAttribute('data-query');
          if (location.hash !== href) history.pushState(null, '', href);
          if (isSmallScreen() && document.body.classList.contains('sidebar-open') && a.closest('#sidebar')) setSidebarOpen(false, false);
          if (a.closest('#bookmarks-panel')) setBookmarksOpen(false);
          var entry = state.byId[route.entry];
          var p = state.current === entry.id ? Promise.resolve() : loadEntry(entry);
          p.then(function () {
            if (route.target) goToTarget(route.target, true); else { window.scrollTo(0, 0); focusHeading(); }
            saveLast(route.target);
            if (q) { closeResults(false); highlightInContent(q); }
          });
          return;
        }
      }
      var disc = e.target.closest('.disclosure');
      if (disc) { setExpanded(disc, disc.getAttribute('aria-expanded') !== 'true'); return; }
      var hl = e.target.closest('.heading-link');
      if (hl) { copyLink(hl.getAttribute('data-target')); return; }
      var zoom = e.target.closest('.figure-zoom');
      if (zoom) { openLightbox(+zoom.getAttribute('data-index'), zoom); return; }
      var rm = e.target.closest('.bookmark-remove');
      if (rm) {
        var list = bookmarks(); var b = list.splice(+rm.getAttribute('data-index'), 1)[0];
        setBookData('bookmarks', list); renderBookmarks(); updateBookmarkButton();
        announce('Bookmark removed: ' + (b ? b.label : '') + '.');
        var first = $('#bookmarks-list a') || $('#bookmarks-close'); first.focus();
      }
    });

    $('#nav-filter').addEventListener('input', function (e) {
      clearTimeout(state.filterTimer);
      var v = e.target.value;
      state.filterTimer = setTimeout(function () { buildNav(v); }, 200);
    });
    $('#collapse-all').addEventListener('click', function () {
      var expand = !anyExpanded();
      $$('#nav-tree .disclosure').forEach(function (b) { setExpanded(b, expand); });
      updateCollapseAll();
      announce(expand ? 'All contents expanded.' : 'All contents collapsed.');
    });

    $('#search-form').addEventListener('submit', function (e) { e.preventDefault(); runSearch($('#search-input').value, false); });
    $('#search-input').addEventListener('input', function (e) {
      clearTimeout(searchTimer);
      var v = e.target.value;
      searchTimer = setTimeout(function () { runSearch(v, true); }, 400);
    });
    $('#search-input').addEventListener('keydown', function (e) { if (e.key === 'Escape') { closeResults(false); } });
    $('#search-close').addEventListener('click', function () { closeResults(true); });
    $('#search-results').addEventListener('keydown', function (e) { if (e.key === 'Escape') closeResults(true); });

    $('#match-prev').addEventListener('click', function () { showMatch(state.markIndex - 1); });
    $('#match-next').addEventListener('click', function () { showMatch(state.markIndex + 1); });
    $('#match-clear').addEventListener('click', function () { clearHighlights(); announce('Highlights cleared.'); focusHeading(); });

    $('#font-smaller').addEventListener('click', function () { stepFont(-1); });
    $('#font-larger').addEventListener('click', function () { stepFont(1); });
    $('#font-reset').addEventListener('click', function () { applyFont(FONT_DEFAULT, true); });
    $('#theme-btn').addEventListener('click', function () {
      applyTheme(document.documentElement.getAttribute('data-theme') === 'dark' ? 'light' : 'dark', true);
    });

    $('#bookmarks-btn').addEventListener('click', function () { setBookmarksOpen($('#bookmarks-panel').hidden); });
    $('#bookmarks-close').addEventListener('click', function () { setBookmarksOpen(false); $('#bookmarks-btn').focus(); });
    $('#bookmarks-panel').addEventListener('keydown', function (e) { if (e.key === 'Escape') { setBookmarksOpen(false); $('#bookmarks-btn').focus(); } });
    $('#bookmark-here').addEventListener('click', toggleBookmark);

    $('#menu-btn').addEventListener('click', function () {
      if (isSmallScreen()) { setSidebarOpen(!document.body.classList.contains('sidebar-open'), true); return; }
      var collapse = !document.body.classList.contains('sidebar-collapsed');
      // don't leave keyboard focus inside a panel that's disappearing
      if (collapse && $('#sidebar').contains(document.activeElement)) $('#menu-btn').focus();
      applySidebarCollapsed(collapse, true);
    });
    $('#sidebar-overlay').addEventListener('click', function () { setSidebarOpen(false, true); });
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && document.body.classList.contains('sidebar-open')) setSidebarOpen(false, true);
    });

    var dlg = $('#lightbox');
    $('#lightbox-close').addEventListener('click', closeLightbox);
    $('#lightbox-prev').addEventListener('click', function () { stepLightbox(-1); });
    $('#lightbox-next').addEventListener('click', function () { stepLightbox(1); });
    dlg.addEventListener('keydown', function (e) {
      if (e.key === 'ArrowLeft') stepLightbox(-1);
      if (e.key === 'ArrowRight') stepLightbox(1);
    });
    dlg.addEventListener('close', function () {
      var opener = state.figures[state.figIndex] && state.figures[state.figIndex].closest('.figure-zoom');
      (opener || state.lightboxOpener || $('#content-area')).focus();
    });
    dlg.addEventListener('click', function (e) { if (e.target === dlg) closeLightbox(); });

    window.addEventListener('scroll', onScroll, { passive: true });
    window.addEventListener('resize', function () {
      if (!isSmallScreen() && document.body.classList.contains('sidebar-open')) setSidebarOpen(false, false);
      syncMenuButton();
    });
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
