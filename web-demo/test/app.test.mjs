// Checks that public/js/app.js links to the names it imports. app.js runs the
// page and needs a browser, so how it uses those modules is checked by hand.

import assert from "node:assert/strict";
import { register } from "node:module";
import { test } from "node:test";

const PUBLIC = new URL("../public/", import.meta.url);

// The page imports its modules by their paths on the site, and MediaPipe's
// bundle is fetched, not committed. These hooks resolve each path into public/
// and the bundle to a stand-in with the names that app.js imports from it. Node
// loads hooks as a module, and a module file under test/ would be run as a test
// file of its own, so the hooks are given as the module's source.
const HOOKS = `
let root;
export function initialize(data) {
  root = data.root;
}
const BUNDLE =
  "data:text/javascript,export const FaceLandmarker = {}; export const FilesetResolver = {};";
export async function resolve(specifier, context, next) {
  if (specifier === "/vendor/vision_bundle.mjs") return { url: BUNDLE, shortCircuit: true };
  if (specifier.startsWith("/js/")) {
    return { url: new URL(specifier.slice(1), root).href, shortCircuit: true };
  }
  return next(specifier, context);
}
`;

test("app.js links to every name it imports", async () => {
  register(`data:text/javascript,${encodeURIComponent(HOOKS)}`, { data: { root: PUBLIC.href } });
  // A missing module or export fails the import before app.js runs. Once the
  // imports link, app.js runs until its first use of the page, which Node lacks.
  await assert.rejects(import(new URL("js/app.js", PUBLIC).href), {
    name: "ReferenceError",
    message: "document is not defined",
  });
});
