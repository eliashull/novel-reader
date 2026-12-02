/* NOVEL Library — search across every book, subject filter, theme, and
 * "continue reading" links. The list of books is plain HTML written by
 * pipeline/library.py; this script only adds to it, so the page works
 * without JavaScript too.
 *
 * Search uses MeiliSearch when config.js (shared with the reader) sets
 * `search`, and each book's search-index.json otherwise.
 *
 * Accessibility: labelled search with results announced in a status region,
 * filter buttons that report their state (aria-pressed), focus kept where the
 * user is, and every control reachable and usable by keyboard.
 */
(function () {
  'use strict';

  var CATALOG = JSON.parse(document.getElementById('catalog').textContent);
  var CFG = Object.assign({ booksPath: CATALOG.books_path || 'books/', search: null }, window.NOVEL_CONFIG || {});
  var READER = CATALOG.reader_url || 'reader/';
  var STORE_KEY = 'novel_reader_v4';           // shared with the reader: theme and reading positions
  var PAGE = 20, MAX = 100;

  var $ = function (sel, root) { return (root || document).querySelector(sel); };
  var $$ = function (sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); };
  var byId = {};
  CATALOG.books.forEach(function (b) { byId[b.id] = b; });

  var state = { subject: '', hits: [], shown: 0, query: '', token: 0, indexes: {} };

  // ── Helpers ──────────────────────────────────────────────────────────────
  function load() { try { return JSON.parse(localStorage.getItem(STORE_KEY) || '{}'); } catch (e) { return {}; } }
  function save(d) { try { localStorage.setItem(STORE_KEY, JSON.stringify(d)); } catch (e) { /* private mode */ } }
  var statusTimer;
  function announce(msg) {
    var s = $('#status');
    s.textContent = '';
    clearTimeout(statusTimer);
    statusTimer = setTimeout(function () { s.textContent = msg; }, 80);
  }
  function el(tag, attrs, text) {
    var n = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) { n.setAttribute(k, attrs[k]); });
    if (text != null) n.textContent = text;
    return n;
  }
  function escapeRegex(s) { return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'); }
  function plural(n, word) { return n + ' ' + word + (n === 1 ? '' : 's'); }
  function readerUrl(book, entry, target, q) {
    return READER + '?book=' + encodeURIComponent(book) + (q ? '&q=' + encodeURIComponent(q) : '') +
      (entry ? '#' + encodeURIComponent(entry) + (target ? '/' + encodeURIComponent(target) : '') : '');
  }
  function booksInView() {
    return CATALOG.books.filter(function (b) { return !state.subject || b.subjects.indexOf(state.subject) >= 0; });
  }

  // ── Theme (the reader's setting) ─────────────────────────────────────────
  function applyTheme(theme, persist) {
    document.documentElement.setAttribute('data-theme', theme);
    $('#theme-btn').setAttribute('aria-pressed', String(theme === 'dark'));
    if (persist) {
      var d = load(); d.settings = d.settings || {}; d.settings.theme = theme; save(d);
      announce(theme === 'dark' ? 'Dark mode on.' : 'Dark mode off.');
    }
  }

  // ── Continue reading ─────────────────────────────────────────────────────
  function showContinue() {
    var books = load().books || {};
    $$('[data-continue]').forEach(function (a) {
      var id = a.getAttribute('data-continue');
      var last = books[id] && books[id].last;
      var b = byId[id];
      if (!last || !b || !b.entries[last.entry]) return;
      a.setAttribute('href', readerUrl(id, last.entry, last.target));
      $('span', a).textContent = 'Continue reading: ' + b.entries[last.entry];
      a.hidden = false;
    });
  }

  // ── Subject filter ───────────────────────────────────────────────────────
  function setSubject(subject, announceIt) {
    state.subject = subject;
    $$('.chip').forEach(function (c) { c.setAttribute('aria-pressed', String(c.getAttribute('data-subject') === subject)); });
    var shown = 0;
    $$('#book-list > li, #soon-list > li').forEach(function (li) {
      var subs = (li.getAttribute('data-subjects') || '').split('|');
      var visible = !subject || subs.indexOf(subject) >= 0;
      li.hidden = !visible;
      if (visible && li.parentNode.id === 'book-list') shown++;
    });
    $('#book-count').textContent = plural(shown, 'title');
    $('#empty-filter').hidden = shown > 0 || !$('#book-list');
    if (announceIt) announce('Showing ' + plural(shown, 'title') + (subject ? ' in ' + subject : '') + '.');
    if (state.query) runSearch(state.query, true);
  }

  // ── Search ───────────────────────────────────────────────────────────────
  var typingTimer, busyTimer, slowTimer;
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

  function runSearch(query, quiet) {
    clearTimeout(typingTimer);
    var q = query.trim();
    var token = ++state.token;               // results of an older search are dropped
    if (q.length < 2) {
      clearResults(false);
      if (!quiet && q.length) announce('Type at least two characters to search.');
      return;
    }
    state.query = q;
    setUrlQuery(q);
    setSearching(true);
    var books = booksInView().map(function (b) { return b.id; });
    var search = !books.length ? Promise.resolve([])          // a subject with no books yet
      : (CFG.search && CFG.search.endpoint)
      ? remoteSearch(q, books).catch(function () { return localSearch(q, books); })
      : localSearch(q, books);
    search.then(function (hits) {
      if (token !== state.token) return;
      setSearching(false);
      state.hits = hits;
      state.shown = 0;
      $('#result-list').innerHTML = '';
      showMore(false);
      var title = hits.length
        ? plural(hits.length, 'result').replace(/^(\d+)/, hits.length >= MAX ? '$1+' : '$1') + ' for “' + q + '”'
        : 'No results for “' + q + '”';
      $('#results-title').textContent = title;
      $('#results-empty').hidden = hits.length > 0;
      $('#results-empty').textContent = hits.length ? '' :
        'Try fewer or different words' + (state.subject ? ', or show all titles' : '') + '.';
      $('#results').hidden = false;
      announce(title + (hits.length ? '. The results follow the search box.' : '.'));
    }).catch(function () {
      if (token !== state.token) return;
      setSearching(false);
      $('#results-title').textContent = 'Search isn’t available right now';
      $('#result-list').innerHTML = '';
      $('#results-empty').hidden = false;
      $('#results-empty').textContent = 'Please try again later. You can still open each book and search inside it.';
      $('#results-more').hidden = true;
      $('#results').hidden = false;
      announce('Search isn’t available right now.');
    });
  }

  function remoteSearch(q, books) {
    var s = CFG.search;
    var headers = { 'Content-Type': 'application/json' };
    if (s.key) headers.Authorization = 'Bearer ' + s.key;
    var url = s.endpoint.replace(/\/$/, '') + (s.index ? '/indexes/' + s.index + '/search' : '');
    var body = { q: q, limit: MAX, attributesToCrop: ['text'], cropLength: 30, attributesToHighlight: [] };
    if (books.length !== CATALOG.books.length) {
      body.filter = [books.map(function (id) { return 'book = "' + id + '"'; })];   // any of these books
    }
    return fetch(url, { method: 'POST', headers: headers, body: JSON.stringify(body) })
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
      .then(function (data) {
        return (data.hits || []).filter(function (h) { return byId[h.book]; }).map(function (h) {
          return { book: h.book, entry: h.entry, entryTitle: h.entryTitle, headingId: h.headingId,
                   headingText: h.headingText, page: h.page,
                   snippet: (h._formatted && h._formatted.text) || String(h.text || '').slice(0, 220) };
        });
      });
  }

  function bookIndex(id) {
    if (!state.indexes[id]) {
      state.indexes[id] = fetch(CFG.booksPath + id + '/search-index.json')
        .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
        .catch(function (err) { delete state.indexes[id]; throw err; });
    }
    return state.indexes[id];
  }

  function localSearch(q, books) {
    var terms = q.toLowerCase().split(/\s+/).filter(Boolean);
    var phrase = q.toLowerCase();
    return Promise.all(books.map(function (id) {
      return bookIndex(id).then(function (records) { return { id: id, records: records }; },
                                function () { return { id: id, records: [] }; });
    })).then(function (all) {
      if (books.length && all.every(function (x) { return !x.records.length; })) throw new Error('no indexes');
      var hits = [];
      all.forEach(function (x) {
        x.records.forEach(function (r) {
          var text = String(r.text || '').toLowerCase(), head = (r.headingText || '').toLowerCase(),
              title = (r.entryTitle || '').toLowerCase();
          var score = 0;
          for (var i = 0; i < terms.length; i++) {
            var t = terms[i];
            var inText = text.split(t).length - 1, inHead = head.indexOf(t) >= 0, inTitle = title.indexOf(t) >= 0;
            if (!inText && !inHead && !inTitle) return;
            score += Math.min(inText, 12) + (inHead ? 20 : 0) + (inTitle ? 8 : 0);
          }
          if (text.indexOf(phrase) >= 0) score += 15;
          var at = Math.max(0, text.indexOf(terms[0]) - 80);
          var snippet = (at > 0 ? '…' : '') + String(r.text).slice(at, at + 220) + (at + 220 < r.text.length ? '…' : '');
          hits.push({ book: x.id, entry: r.entry, entryTitle: r.entryTitle, headingId: r.headingId,
                      headingText: r.headingText, page: r.page, snippet: snippet, score: score });
        });
      });
      hits.sort(function (a, b) { return b.score - a.score; });
      return hits.slice(0, MAX);
    });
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

  function showMore(moveFocus) {
    var list = $('#result-list');
    var start = state.shown, end = Math.min(state.hits.length, start + PAGE);
    var first = null;
    for (var i = start; i < end; i++) {
      var h = state.hits[i], b = byId[h.book];
      var li = el('li', { class: 'result' });
      li.appendChild(el('p', { class: 'result-book' }, b.title + (b.edition ? ' · ' + b.edition + (/ed/i.test(b.edition) ? '' : ' ed.') : '')));
      var where = b.entries[h.entry] || h.entryTitle || '';
      if (h.headingText && h.headingText !== h.entryTitle) where += ' › ' + h.headingText;
      var a = el('a', { class: 'result-link', href: readerUrl(h.book, h.entry, h.headingId, state.query) }, where);
      li.appendChild(a);
      var p = el('p', { class: 'result-snippet' });
      p.appendChild(markTerms(String(h.snippet || '').replace(/<\/?[^>]+>/g, ''), state.query));
      li.appendChild(p);
      if (h.page) li.appendChild(el('p', { class: 'result-page' }, 'Page ' + h.page));
      list.appendChild(li);
      if (!first) first = a;
    }
    state.shown = end;
    var left = state.hits.length - end;
    $('#results-more').hidden = left <= 0;
    $('#results-more').textContent = 'Show more results (' + left + ' more)';
    if (moveFocus && first) {
      first.focus();
      announce('Showing results ' + (start + 1) + ' to ' + end + ' of ' + state.hits.length + '.');
    }
  }

  function clearResults(returnFocus) {
    state.token++;
    setSearching(false);
    state.query = '';
    state.hits = [];
    $('#results').hidden = true;
    $('#result-list').innerHTML = '';
    setUrlQuery('');
    if (returnFocus) { $('#search-input').value = ''; $('#search-input').focus(); announce('Search cleared.'); }
  }

  // keep the search in the address, so Back from the reader returns to the results
  function setUrlQuery(q) {
    try {
      var url = new URL(location.href);
      if (q) url.searchParams.set('q', q); else url.searchParams.delete('q');
      history.replaceState(null, '', url.pathname + url.search + url.hash);
    } catch (e) { /* old browser */ }
  }

  // ── Wiring ───────────────────────────────────────────────────────────────
  function init() {
    applyTheme(document.documentElement.getAttribute('data-theme') || 'light', false);
    $('#theme-btn').addEventListener('click', function () {
      applyTheme(document.documentElement.getAttribute('data-theme') === 'dark' ? 'light' : 'dark', true);
    });

    $$('.chip').forEach(function (c) {
      c.addEventListener('click', function () { setSubject(c.getAttribute('data-subject'), true); });
    });

    var input = $('#search-input');
    $('#search-form').addEventListener('submit', function (ev) { ev.preventDefault(); runSearch(input.value, false); });
    input.addEventListener('input', function () {
      clearTimeout(typingTimer);
      if (!input.value.trim()) { clearResults(false); return; }
      typingTimer = setTimeout(function () { runSearch(input.value, true); }, 350);
    });
    input.addEventListener('keydown', function (ev) {
      if (ev.key === 'Escape' && (input.value || !$('#results').hidden)) { ev.preventDefault(); clearResults(true); }
    });
    $('#results-clear').addEventListener('click', function () { clearResults(true); });
    $('#results-more').addEventListener('click', function () { showMore(true); });

    showContinue();
    var q = new URLSearchParams(location.search).get('q');
    if (q) { input.value = q; runSearch(q, true); }
  }

  init();
})();
