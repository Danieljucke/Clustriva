'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const snippetPath = process.env.CLUSTRIVA_FOLDER_DROP_SOURCE ||
  path.resolve(__dirname, '../../src/public/index.html');
const html = fs.readFileSync(snippetPath, 'utf8');
const scriptMatch = html.match(/<script data-clustriva-folder-drop>([\s\S]*?)<\/script>/);
assert.ok(scriptMatch, 'snippet exposes its controller in a marked script block');

const moduleBox = { exports: {} };
const browserWindow = {};
vm.runInNewContext(scriptMatch[1], {
  module: moduleBox,
  exports: moduleBox.exports,
  window: browserWindow,
  setTimeout,
  clearTimeout,
});
const { createController, defaultNativeResolver } = moduleBox.exports;
assert.equal(typeof createController, 'function');

class FakeNode {
  constructor() {
    this.listeners = new Map();
    this.attrs = new Map();
    this.classList = {
      values: new Set(),
      add: value => this.classList.values.add(value),
      remove: value => this.classList.values.delete(value),
      contains: value => this.classList.values.has(value),
    };
    this.focused = false;
    this.textContent = '';
  }
  addEventListener(type, handler) { this.listeners.set(type, handler); }
  removeEventListener(type, handler) {
    if (this.listeners.get(type) === handler) this.listeners.delete(type);
  }
  setAttribute(name, value) { this.attrs.set(name, String(value)); }
  removeAttribute(name) { this.attrs.delete(name); }
  focus() { this.focused = true; }
  async dispatch(type, extra = {}) {
    const event = {
      type,
      defaultPrevented: false,
      preventDefault() { this.defaultPrevented = true; },
      stopPropagation() {},
      ...extra,
    };
    const result = this.listeners.get(type)?.(event);
    if (result && typeof result.then === 'function') await result;
    return event;
  }
}

function fixture(overrides = {}) {
  const zone = new FakeNode();
  const chooseButton = new FakeNode();
  const status = new FakeNode();
  const calls = { choose: 0, folders: [], errors: [] };
  const controller = createController({
    zone,
    chooseButton,
    status,
    requestChoose: () => { calls.choose += 1; },
    onFolder: folder => { calls.folders.push(folder); },
    onError: error => { calls.errors.push(error); },
    ...overrides,
  });
  return { zone, chooseButton, status, calls, controller };
}

async function run() {
  assert.match(html, /@media\s*\(prefers-reduced-motion:\s*reduce\)/,
    'motion is disabled for people who request reduced motion');
  assert.doesNotMatch(scriptMatch[1], /webkitRelativePath|\.path\b/,
    'the browser must not guess a local path from File objects');

  {
    browserWindow.pywebview = {};
    browserWindow.__clustrivaLocalToken = 'session-secret';
    const pending = defaultNativeResolver(20);
    assert.equal(browserWindow.clustrivaNativeFolderDrop({
      token: 'wrong-secret', timeStamp: 20, folder: 'C:\\Users\\Ada\\Spoofed'
    }), false, 'native delivery must carry the current authenticated session token');
    assert.equal(browserWindow.clustrivaNativeFolderDrop({
      token: 'session-secret', timeStamp: 19, folder: '/unrelated'
    }), false, 'a reply for a separate drop cannot settle this request');
    assert.equal(browserWindow.clustrivaNativeFolderDrop({
      token: 'session-secret', timeStamp: 20, folder: 'C:\\Users\\Ada\\Downloads'
    }), true);
    assert.equal((await pending).folder, 'C:\\Users\\Ada\\Downloads');
    delete browserWindow.pywebview;
    delete browserWindow.__clustrivaLocalToken;
  }

  {
    const f = fixture();
    await f.zone.dispatch('dragenter');
    assert.ok(f.zone.classList.contains('is-dragging'));
    await f.zone.dispatch('dragleave');
    assert.ok(!f.zone.classList.contains('is-dragging'));

    const files = {};
    Object.defineProperty(files, '0', { get() { throw new Error('file data must not be inspected'); } });
    const drop = await f.zone.dispatch('drop', { dataTransfer: { files } });
    assert.ok(drop.defaultPrevented, 'a drop never navigates the browser');
    assert.equal(f.calls.choose, 1, 'ordinary browsers open the safe folder chooser');
    assert.deepEqual(f.calls.folders, []);
    assert.ok(f.chooseButton.focused, 'fallback points keyboard users to Choose a folder');
  }

  {
    let resolverArguments = -1;
    const f = fixture({
      resolveNativeDrop: async function () {
        resolverArguments = arguments.length;
        return { authenticated: true, folder: 'C:\\Users\\Ada\\Downloads' };
      },
    });
    await f.zone.dispatch('drop', { dataTransfer: { files: [{ path: '/must/not/be-read' }] } });
    assert.equal(resolverArguments, 1, 'native resolver uses its own trusted drop context');
    assert.deepEqual(f.calls.folders, ['C:\\Users\\Ada\\Downloads']);
    assert.equal(f.calls.choose, 0);
  }

  for (const reply of [
    { authenticated: false, folder: 'C:\\spoofed' },
    { authenticated: true, folder: '' },
    null,
  ]) {
    const f = fixture({ resolveNativeDrop: async () => reply });
    await f.zone.dispatch('drop');
    assert.equal(f.calls.choose, 1, 'untrusted or empty native replies fall back to chooser');
    assert.deepEqual(f.calls.folders, []);
  }

  {
    const f = fixture({ resolveNativeDrop: async () => { throw new Error('bridge unavailable'); } });
    await f.zone.dispatch('drop');
    assert.equal(f.calls.choose, 1, 'native bridge failure is recoverable');
    assert.equal(f.calls.errors.length, 0, 'bridge absence is not shown as a fatal error');
  }

  {
    const f = fixture();
    f.controller.destroy();
    await f.zone.dispatch('drop');
    assert.equal(f.calls.choose, 0, 'destroy removes component listeners');
  }

  console.log('folder_drop_unit: all checks passed');
}

run().catch(error => {
  console.error(error.stack || error);
  process.exitCode = 1;
});
