/* Copy to config.js (next to index.html) to change the reader's settings. The library
   page reads this file too. Without config.js both use the defaults below, and search
   each book's own search-index.json, which works anywhere (slower for many books). */
window.NOVEL_CONFIG = {
  booksPath: '../books/',                  // where the built books are, relative to the reader
  homeUrl: 'https://novel.utah.edu/',      // the logo and "NOVEL" link
  libraryUrl: '../',                       // the "Library" link: the library page is /library/
  // MeiliSearch, through the Apache route that adds the search key itself (docs/08-server.md).
  // An absolute path, because the library page and the reader are at different depths:
  // search: { endpoint: '/library/api/search' }
};
