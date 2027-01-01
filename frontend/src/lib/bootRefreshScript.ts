/**
 * The build's half of the early session refresh: the inline script that sends
 * it and the step that writes the script into the app shell. The Vite config
 * imports this module, so it names no browser type. `bootRefresh` holds the
 * half the identity client runs.
 */

/** The refresh route, on the API origin. */
const REFRESH_PATH = '/api/auth/refresh';

/** The meta tag the build writes the API origin into, for the inline script. */
export const API_ORIGIN_META = 'standupless-api-origin';

/**
 * The inline script's body. It is the same text in every environment, since
 * the Content-Security-Policy allows it by hash, so it reads the API origin
 * from the meta tag. It runs only on workspace paths: the root may redirect
 * before the bundle loads, which would spend the cookie twice. `keepalive`
 * lets the rotated cookie land when the page is left before the answer. Any
 * failure leaves the identity client to refresh as it would have.
 */
export const BOOT_REFRESH_SCRIPT =
  `(function(){try{if(location.pathname.indexOf('/w/')!==0)return;` +
  `var m=document.querySelector('meta[name="${API_ORIGIN_META}"]');if(!m)return;` +
  `var u=m.getAttribute('content')+'${REFRESH_PATH}';` +
  `var r=fetch(u,{method:'POST',credentials:'include',keepalive:true});` +
  `r.catch(function(){});` +
  `window.standuplessBootRefresh={url:u,response:r}}catch(e){}})()`;

/** Where the tags go: ahead of any stylesheet, which would hold a script back. */
const CHARSET_TAG = '<meta charset="UTF-8" />';

/**
 * Adds the inline script and the API origin it reads to the app shell. With no
 * absolute API URL, such as on the dev server behind its proxy, the origin is
 * left out, so the script does nothing and the bundle refreshes. The script
 * itself is always written, so every build ships the hash the policy lists.
 *
 * @param html - The app shell.
 * @param apiUrl - The configured API URL.
 * @returns The shell with the tags added.
 * @throws When the shell has no charset tag to put them after.
 */
export const withBootRefresh = (
  html: string,
  apiUrl: string | undefined
): string => {
  if (!html.includes(CHARSET_TAG)) {
    throw new Error('The app shell has no charset tag to follow');
  }
  const origin =
    apiUrl !== undefined && /^https?:\/\//i.test(apiUrl)
      ? `\n    <meta name="${API_ORIGIN_META}" content="${new URL(apiUrl).origin}" />`
      : '';
  return html.replace(
    CHARSET_TAG,
    () => `${CHARSET_TAG}${origin}\n    <script>${BOOT_REFRESH_SCRIPT}</script>`
  );
};
