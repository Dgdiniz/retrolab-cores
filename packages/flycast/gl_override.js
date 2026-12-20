// flycast-wasm's `build/gl_override.js`, with one change: `GL_EXTENSIONS`
// (0x1F03) answers an empty string without asking WebGL.
//
// The original passed every name other than VERSION and SHADING_LANGUAGE
// to `getParameter`, and `GL_EXTENSIONS` is not a `getParameter` name in
// WebGL: the call returns null and leaves INVALID_ENUM pending on the
// context. RetroArch's GL driver reads that pending error after setting up
// the core's render target, takes it for its own failure, refuses to open
// the video driver and unloads the core — whose main loop then calls into
// the dead driver: "RuntimeError: null function" in gl2_alive. The empty
// answer is what the original returned too, so the core sees the same.
mergeInto(LibraryManager.library, {
  glGetString__deps: ['malloc'],
  glGetString: function(name) {
    if (typeof GL === 'undefined') GL = {};
    if (typeof GL.stringCache === 'undefined') GL.stringCache = {};
    if (typeof GL.stringCache[name] === 'number') return GL.stringCache[name];
    var str = null;
    if (name === 0x1F02) {
      str = 'OpenGL ES 3.0 WebGL 2.0';
    } else if (name === 0x8B8C) {
      str = 'OpenGL ES GLSL ES 3.00';
    } else if (name === 0x1F03) {
      str = '';
    } else {
      var ctx = (typeof GL.currentContext === 'object' && GL.currentContext) ? GL.currentContext.GLctx : null;
      str = ctx ? (ctx.getParameter(name) || '') : '';
    }
    var buf = _malloc(str.length + 1);
    stringToUTF8(str, buf, str.length + 1);
    GL.stringCache[name] = buf;
    return buf;
  }
});
