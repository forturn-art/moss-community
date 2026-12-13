var Ys = { exports: {} }, Ll = {}, Gs = { exports: {} }, M = {};
/**
 * @license React
 * react.production.min.js
 *
 * Copyright (c) Facebook, Inc. and its affiliates.
 *
 * This source code is licensed under the MIT license found in the
 * LICENSE file in the root directory of this source tree.
 */
var xr = Symbol.for("react.element"), hf = Symbol.for("react.portal"), vf = Symbol.for("react.fragment"), yf = Symbol.for("react.strict_mode"), gf = Symbol.for("react.profiler"), wf = Symbol.for("react.provider"), Sf = Symbol.for("react.context"), kf = Symbol.for("react.forward_ref"), _f = Symbol.for("react.suspense"), Ef = Symbol.for("react.memo"), xf = Symbol.for("react.lazy"), Do = Symbol.iterator;
function Cf(e) {
  return e === null || typeof e != "object" ? null : (e = Do && e[Do] || e["@@iterator"], typeof e == "function" ? e : null);
}
var Xs = { isMounted: function() {
  return !1;
}, enqueueForceUpdate: function() {
}, enqueueReplaceState: function() {
}, enqueueSetState: function() {
} }, Zs = Object.assign, Js = {};
function On(e, t, n) {
  this.props = e, this.context = t, this.refs = Js, this.updater = n || Xs;
}
On.prototype.isReactComponent = {};
On.prototype.setState = function(e, t) {
  if (typeof e != "object" && typeof e != "function" && e != null) throw Error("setState(...): takes an object of state variables to update or a function which returns an object of state variables.");
  this.updater.enqueueSetState(this, e, t, "setState");
};
On.prototype.forceUpdate = function(e) {
  this.updater.enqueueForceUpdate(this, e, "forceUpdate");
};
function qs() {
}
qs.prototype = On.prototype;
function Eu(e, t, n) {
  this.props = e, this.context = t, this.refs = Js, this.updater = n || Xs;
}
var xu = Eu.prototype = new qs();
xu.constructor = Eu;
Zs(xu, On.prototype);
xu.isPureReactComponent = !0;
var Io = Array.isArray, bs = Object.prototype.hasOwnProperty, Cu = { current: null }, ea = { key: !0, ref: !0, __self: !0, __source: !0 };
function ta(e, t, n) {
  var r, l = {}, i = null, u = null;
  if (t != null) for (r in t.ref !== void 0 && (u = t.ref), t.key !== void 0 && (i = "" + t.key), t) bs.call(t, r) && !ea.hasOwnProperty(r) && (l[r] = t[r]);
  var o = arguments.length - 2;
  if (o === 1) l.children = n;
  else if (1 < o) {
    for (var s = Array(o), c = 0; c < o; c++) s[c] = arguments[c + 2];
    l.children = s;
  }
  if (e && e.defaultProps) for (r in o = e.defaultProps, o) l[r] === void 0 && (l[r] = o[r]);
  return { $$typeof: xr, type: e, key: i, ref: u, props: l, _owner: Cu.current };
}
function Nf(e, t) {
  return { $$typeof: xr, type: e.type, key: t, ref: e.ref, props: e.props, _owner: e._owner };
}
function Nu(e) {
  return typeof e == "object" && e !== null && e.$$typeof === xr;
}
function jf(e) {
  var t = { "=": "=0", ":": "=2" };
  return "$" + e.replace(/[=:]/g, function(n) {
    return t[n];
  });
}
var Ro = /\/+/g;
function bl(e, t) {
  return typeof e == "object" && e !== null && e.key != null ? jf("" + e.key) : t.toString(36);
}
function Yr(e, t, n, r, l) {
  var i = typeof e;
  (i === "undefined" || i === "boolean") && (e = null);
  var u = !1;
  if (e === null) u = !0;
  else switch (i) {
    case "string":
    case "number":
      u = !0;
      break;
    case "object":
      switch (e.$$typeof) {
        case xr:
        case hf:
          u = !0;
      }
  }
  if (u) return u = e, l = l(u), e = r === "" ? "." + bl(u, 0) : r, Io(l) ? (n = "", e != null && (n = e.replace(Ro, "$&/") + "/"), Yr(l, t, n, "", function(c) {
    return c;
  })) : l != null && (Nu(l) && (l = Nf(l, n + (!l.key || u && u.key === l.key ? "" : ("" + l.key).replace(Ro, "$&/") + "/") + e)), t.push(l)), 1;
  if (u = 0, r = r === "" ? "." : r + ":", Io(e)) for (var o = 0; o < e.length; o++) {
    i = e[o];
    var s = r + bl(i, o);
    u += Yr(i, t, n, s, l);
  }
  else if (s = Cf(e), typeof s == "function") for (e = s.call(e), o = 0; !(i = e.next()).done; ) i = i.value, s = r + bl(i, o++), u += Yr(i, t, n, s, l);
  else if (i === "object") throw t = String(e), Error("Objects are not valid as a React child (found: " + (t === "[object Object]" ? "object with keys {" + Object.keys(e).join(", ") + "}" : t) + "). If you meant to render a collection of children, use an array instead.");
  return u;
}
function Lr(e, t, n) {
  if (e == null) return e;
  var r = [], l = 0;
  return Yr(e, r, "", "", function(i) {
    return t.call(n, i, l++);
  }), r;
}
function Pf(e) {
  if (e._status === -1) {
    var t = e._result;
    t = t(), t.then(function(n) {
      (e._status === 0 || e._status === -1) && (e._status = 1, e._result = n);
    }, function(n) {
      (e._status === 0 || e._status === -1) && (e._status = 2, e._result = n);
    }), e._status === -1 && (e._status = 0, e._result = t);
  }
  if (e._status === 1) return e._result.default;
  throw e._result;
}
var ge = { current: null }, Gr = { transition: null }, zf = { ReactCurrentDispatcher: ge, ReactCurrentBatchConfig: Gr, ReactCurrentOwner: Cu };
function na() {
  throw Error("act(...) is not supported in production builds of React.");
}
M.Children = { map: Lr, forEach: function(e, t, n) {
  Lr(e, function() {
    t.apply(this, arguments);
  }, n);
}, count: function(e) {
  var t = 0;
  return Lr(e, function() {
    t++;
  }), t;
}, toArray: function(e) {
  return Lr(e, function(t) {
    return t;
  }) || [];
}, only: function(e) {
  if (!Nu(e)) throw Error("React.Children.only expected to receive a single React element child.");
  return e;
} };
M.Component = On;
M.Fragment = vf;
M.Profiler = gf;
M.PureComponent = Eu;
M.StrictMode = yf;
M.Suspense = _f;
M.__SECRET_INTERNALS_DO_NOT_USE_OR_YOU_WILL_BE_FIRED = zf;
M.act = na;
M.cloneElement = function(e, t, n) {
  if (e == null) throw Error("React.cloneElement(...): The argument must be a React element, but you passed " + e + ".");
  var r = Zs({}, e.props), l = e.key, i = e.ref, u = e._owner;
  if (t != null) {
    if (t.ref !== void 0 && (i = t.ref, u = Cu.current), t.key !== void 0 && (l = "" + t.key), e.type && e.type.defaultProps) var o = e.type.defaultProps;
    for (s in t) bs.call(t, s) && !ea.hasOwnProperty(s) && (r[s] = t[s] === void 0 && o !== void 0 ? o[s] : t[s]);
  }
  var s = arguments.length - 2;
  if (s === 1) r.children = n;
  else if (1 < s) {
    o = Array(s);
    for (var c = 0; c < s; c++) o[c] = arguments[c + 2];
    r.children = o;
  }
  return { $$typeof: xr, type: e.type, key: l, ref: i, props: r, _owner: u };
};
M.createContext = function(e) {
  return e = { $$typeof: Sf, _currentValue: e, _currentValue2: e, _threadCount: 0, Provider: null, Consumer: null, _defaultValue: null, _globalName: null }, e.Provider = { $$typeof: wf, _context: e }, e.Consumer = e;
};
M.createElement = ta;
M.createFactory = function(e) {
  var t = ta.bind(null, e);
  return t.type = e, t;
};
M.createRef = function() {
  return { current: null };
};
M.forwardRef = function(e) {
  return { $$typeof: kf, render: e };
};
M.isValidElement = Nu;
M.lazy = function(e) {
  return { $$typeof: xf, _payload: { _status: -1, _result: e }, _init: Pf };
};
M.memo = function(e, t) {
  return { $$typeof: Ef, type: e, compare: t === void 0 ? null : t };
};
M.startTransition = function(e) {
  var t = Gr.transition;
  Gr.transition = {};
  try {
    e();
  } finally {
    Gr.transition = t;
  }
};
M.unstable_act = na;
M.useCallback = function(e, t) {
  return ge.current.useCallback(e, t);
};
M.useContext = function(e) {
  return ge.current.useContext(e);
};
M.useDebugValue = function() {
};
M.useDeferredValue = function(e) {
  return ge.current.useDeferredValue(e);
};
M.useEffect = function(e, t) {
  return ge.current.useEffect(e, t);
};
M.useId = function() {
  return ge.current.useId();
};
M.useImperativeHandle = function(e, t, n) {
  return ge.current.useImperativeHandle(e, t, n);
};
M.useInsertionEffect = function(e, t) {
  return ge.current.useInsertionEffect(e, t);
};
M.useLayoutEffect = function(e, t) {
  return ge.current.useLayoutEffect(e, t);
};
M.useMemo = function(e, t) {
  return ge.current.useMemo(e, t);
};
M.useReducer = function(e, t, n) {
  return ge.current.useReducer(e, t, n);
};
M.useRef = function(e) {
  return ge.current.useRef(e);
};
M.useState = function(e) {
  return ge.current.useState(e);
};
M.useSyncExternalStore = function(e, t, n) {
  return ge.current.useSyncExternalStore(e, t, n);
};
M.useTransition = function() {
  return ge.current.useTransition();
};
M.version = "18.3.1";
Gs.exports = M;
var R = Gs.exports;
/**
 * @license React
 * react-jsx-runtime.production.min.js
 *
 * Copyright (c) Facebook, Inc. and its affiliates.
 *
 * This source code is licensed under the MIT license found in the
 * LICENSE file in the root directory of this source tree.
 */
var Lf = R, Tf = Symbol.for("react.element"), Of = Symbol.for("react.fragment"), Df = Object.prototype.hasOwnProperty, If = Lf.__SECRET_INTERNALS_DO_NOT_USE_OR_YOU_WILL_BE_FIRED.ReactCurrentOwner, Rf = { key: !0, ref: !0, __self: !0, __source: !0 };
function ra(e, t, n) {
  var r, l = {}, i = null, u = null;
  n !== void 0 && (i = "" + n), t.key !== void 0 && (i = "" + t.key), t.ref !== void 0 && (u = t.ref);
  for (r in t) Df.call(t, r) && !Rf.hasOwnProperty(r) && (l[r] = t[r]);
  if (e && e.defaultProps) for (r in t = e.defaultProps, t) l[r] === void 0 && (l[r] = t[r]);
  return { $$typeof: Tf, type: e, key: i, ref: u, props: l, _owner: If.current };
}
Ll.Fragment = Of;
Ll.jsx = ra;
Ll.jsxs = ra;
Ys.exports = Ll;
var p = Ys.exports, la = { exports: {} }, Te = {}, ia = { exports: {} }, ua = {};
/**
 * @license React
 * scheduler.production.min.js
 *
 * Copyright (c) Facebook, Inc. and its affiliates.
 *
 * This source code is licensed under the MIT license found in the
 * LICENSE file in the root directory of this source tree.
 */
(function(e) {
  function t(E, L) {
    var T = E.length;
    E.push(L);
    e: for (; 0 < T; ) {
      var A = T - 1 >>> 1, J = E[A];
      if (0 < l(J, L)) E[A] = L, E[T] = J, T = A;
      else break e;
    }
  }
  function n(E) {
    return E.length === 0 ? null : E[0];
  }
  function r(E) {
    if (E.length === 0) return null;
    var L = E[0], T = E.pop();
    if (T !== L) {
      E[0] = T;
      e: for (var A = 0, J = E.length, Be = J >>> 1; A < Be; ) {
        var He = 2 * (A + 1) - 1, lt = E[He], We = He + 1, Rn = E[We];
        if (0 > l(lt, T)) We < J && 0 > l(Rn, lt) ? (E[A] = Rn, E[We] = T, A = We) : (E[A] = lt, E[He] = T, A = He);
        else if (We < J && 0 > l(Rn, T)) E[A] = Rn, E[We] = T, A = We;
        else break e;
      }
    }
    return L;
  }
  function l(E, L) {
    var T = E.sortIndex - L.sortIndex;
    return T !== 0 ? T : E.id - L.id;
  }
  if (typeof performance == "object" && typeof performance.now == "function") {
    var i = performance;
    e.unstable_now = function() {
      return i.now();
    };
  } else {
    var u = Date, o = u.now();
    e.unstable_now = function() {
      return u.now() - o;
    };
  }
  var s = [], c = [], v = 1, h = null, m = 3, S = !1, _ = !1, x = !1, O = typeof setTimeout == "function" ? setTimeout : null, f = typeof clearTimeout == "function" ? clearTimeout : null, a = typeof setImmediate < "u" ? setImmediate : null;
  typeof navigator < "u" && navigator.scheduling !== void 0 && navigator.scheduling.isInputPending !== void 0 && navigator.scheduling.isInputPending.bind(navigator.scheduling);
  function d(E) {
    for (var L = n(c); L !== null; ) {
      if (L.callback === null) r(c);
      else if (L.startTime <= E) r(c), L.sortIndex = L.expirationTime, t(s, L);
      else break;
      L = n(c);
    }
  }
  function g(E) {
    if (x = !1, d(E), !_) if (n(s) !== null) _ = !0, rt(C);
    else {
      var L = n(c);
      L !== null && tn(g, L.startTime - E);
    }
  }
  function C(E, L) {
    _ = !1, x && (x = !1, f(z), z = -1), S = !0;
    var T = m;
    try {
      for (d(L), h = n(s); h !== null && (!(h.expirationTime > L) || E && !re()); ) {
        var A = h.callback;
        if (typeof A == "function") {
          h.callback = null, m = h.priorityLevel;
          var J = A(h.expirationTime <= L);
          L = e.unstable_now(), typeof J == "function" ? h.callback = J : h === n(s) && r(s), d(L);
        } else r(s);
        h = n(s);
      }
      if (h !== null) var Be = !0;
      else {
        var He = n(c);
        He !== null && tn(g, He.startTime - L), Be = !1;
      }
      return Be;
    } finally {
      h = null, m = T, S = !1;
    }
  }
  var j = !1, P = null, z = -1, Z = 5, F = -1;
  function re() {
    return !(e.unstable_now() - F < Z);
  }
  function De() {
    if (P !== null) {
      var E = e.unstable_now();
      F = E;
      var L = !0;
      try {
        L = P(!0, E);
      } finally {
        L ? Ut() : (j = !1, P = null);
      }
    } else j = !1;
  }
  var Ut;
  if (typeof a == "function") Ut = function() {
    a(De);
  };
  else if (typeof MessageChannel < "u") {
    var Ce = new MessageChannel(), Yl = Ce.port2;
    Ce.port1.onmessage = De, Ut = function() {
      Yl.postMessage(null);
    };
  } else Ut = function() {
    O(De, 0);
  };
  function rt(E) {
    P = E, j || (j = !0, Ut());
  }
  function tn(E, L) {
    z = O(function() {
      E(e.unstable_now());
    }, L);
  }
  e.unstable_IdlePriority = 5, e.unstable_ImmediatePriority = 1, e.unstable_LowPriority = 4, e.unstable_NormalPriority = 3, e.unstable_Profiling = null, e.unstable_UserBlockingPriority = 2, e.unstable_cancelCallback = function(E) {
    E.callback = null;
  }, e.unstable_continueExecution = function() {
    _ || S || (_ = !0, rt(C));
  }, e.unstable_forceFrameRate = function(E) {
    0 > E || 125 < E ? console.error("forceFrameRate takes a positive int between 0 and 125, forcing frame rates higher than 125 fps is not supported") : Z = 0 < E ? Math.floor(1e3 / E) : 5;
  }, e.unstable_getCurrentPriorityLevel = function() {
    return m;
  }, e.unstable_getFirstCallbackNode = function() {
    return n(s);
  }, e.unstable_next = function(E) {
    switch (m) {
      case 1:
      case 2:
      case 3:
        var L = 3;
        break;
      default:
        L = m;
    }
    var T = m;
    m = L;
    try {
      return E();
    } finally {
      m = T;
    }
  }, e.unstable_pauseExecution = function() {
  }, e.unstable_requestPaint = function() {
  }, e.unstable_runWithPriority = function(E, L) {
    switch (E) {
      case 1:
      case 2:
      case 3:
      case 4:
      case 5:
        break;
      default:
        E = 3;
    }
    var T = m;
    m = E;
    try {
      return L();
    } finally {
      m = T;
    }
  }, e.unstable_scheduleCallback = function(E, L, T) {
    var A = e.unstable_now();
    switch (typeof T == "object" && T !== null ? (T = T.delay, T = typeof T == "number" && 0 < T ? A + T : A) : T = A, E) {
      case 1:
        var J = -1;
        break;
      case 2:
        J = 250;
        break;
      case 5:
        J = 1073741823;
        break;
      case 4:
        J = 1e4;
        break;
      default:
        J = 5e3;
    }
    return J = T + J, E = { id: v++, callback: L, priorityLevel: E, startTime: T, expirationTime: J, sortIndex: -1 }, T > A ? (E.sortIndex = T, t(c, E), n(s) === null && E === n(c) && (x ? (f(z), z = -1) : x = !0, tn(g, T - A))) : (E.sortIndex = J, t(s, E), _ || S || (_ = !0, rt(C))), E;
  }, e.unstable_shouldYield = re, e.unstable_wrapCallback = function(E) {
    var L = m;
    return function() {
      var T = m;
      m = L;
      try {
        return E.apply(this, arguments);
      } finally {
        m = T;
      }
    };
  };
})(ua);
ia.exports = ua;
var Mf = ia.exports;
/**
 * @license React
 * react-dom.production.min.js
 *
 * Copyright (c) Facebook, Inc. and its affiliates.
 *
 * This source code is licensed under the MIT license found in the
 * LICENSE file in the root directory of this source tree.
 */
var Ff = R, Le = Mf;
function w(e) {
  for (var t = "https://reactjs.org/docs/error-decoder.html?invariant=" + e, n = 1; n < arguments.length; n++) t += "&args[]=" + encodeURIComponent(arguments[n]);
  return "Minified React error #" + e + "; visit " + t + " for the full message or use the non-minified dev environment for full errors and additional helpful warnings.";
}
var oa = /* @__PURE__ */ new Set(), or = {};
function bt(e, t) {
  Cn(e, t), Cn(e + "Capture", t);
}
function Cn(e, t) {
  for (or[e] = t, e = 0; e < t.length; e++) oa.add(t[e]);
}
var dt = !(typeof window > "u" || typeof window.document > "u" || typeof window.document.createElement > "u"), zi = Object.prototype.hasOwnProperty, Uf = /^[:A-Z_a-z\u00C0-\u00D6\u00D8-\u00F6\u00F8-\u02FF\u0370-\u037D\u037F-\u1FFF\u200C-\u200D\u2070-\u218F\u2C00-\u2FEF\u3001-\uD7FF\uF900-\uFDCF\uFDF0-\uFFFD][:A-Z_a-z\u00C0-\u00D6\u00D8-\u00F6\u00F8-\u02FF\u0370-\u037D\u037F-\u1FFF\u200C-\u200D\u2070-\u218F\u2C00-\u2FEF\u3001-\uD7FF\uF900-\uFDCF\uFDF0-\uFFFD\-.0-9\u00B7\u0300-\u036F\u203F-\u2040]*$/, Mo = {}, Fo = {};
function $f(e) {
  return zi.call(Fo, e) ? !0 : zi.call(Mo, e) ? !1 : Uf.test(e) ? Fo[e] = !0 : (Mo[e] = !0, !1);
}
function Af(e, t, n, r) {
  if (n !== null && n.type === 0) return !1;
  switch (typeof t) {
    case "function":
    case "symbol":
      return !0;
    case "boolean":
      return r ? !1 : n !== null ? !n.acceptsBooleans : (e = e.toLowerCase().slice(0, 5), e !== "data-" && e !== "aria-");
    default:
      return !1;
  }
}
function Bf(e, t, n, r) {
  if (t === null || typeof t > "u" || Af(e, t, n, r)) return !0;
  if (r) return !1;
  if (n !== null) switch (n.type) {
    case 3:
      return !t;
    case 4:
      return t === !1;
    case 5:
      return isNaN(t);
    case 6:
      return isNaN(t) || 1 > t;
  }
  return !1;
}
function we(e, t, n, r, l, i, u) {
  this.acceptsBooleans = t === 2 || t === 3 || t === 4, this.attributeName = r, this.attributeNamespace = l, this.mustUseProperty = n, this.propertyName = e, this.type = t, this.sanitizeURL = i, this.removeEmptyString = u;
}
var ce = {};
"children dangerouslySetInnerHTML defaultValue defaultChecked innerHTML suppressContentEditableWarning suppressHydrationWarning style".split(" ").forEach(function(e) {
  ce[e] = new we(e, 0, !1, e, null, !1, !1);
});
[["acceptCharset", "accept-charset"], ["className", "class"], ["htmlFor", "for"], ["httpEquiv", "http-equiv"]].forEach(function(e) {
  var t = e[0];
  ce[t] = new we(t, 1, !1, e[1], null, !1, !1);
});
["contentEditable", "draggable", "spellCheck", "value"].forEach(function(e) {
  ce[e] = new we(e, 2, !1, e.toLowerCase(), null, !1, !1);
});
["autoReverse", "externalResourcesRequired", "focusable", "preserveAlpha"].forEach(function(e) {
  ce[e] = new we(e, 2, !1, e, null, !1, !1);
});
"allowFullScreen async autoFocus autoPlay controls default defer disabled disablePictureInPicture disableRemotePlayback formNoValidate hidden loop noModule noValidate open playsInline readOnly required reversed scoped seamless itemScope".split(" ").forEach(function(e) {
  ce[e] = new we(e, 3, !1, e.toLowerCase(), null, !1, !1);
});
["checked", "multiple", "muted", "selected"].forEach(function(e) {
  ce[e] = new we(e, 3, !0, e, null, !1, !1);
});
["capture", "download"].forEach(function(e) {
  ce[e] = new we(e, 4, !1, e, null, !1, !1);
});
["cols", "rows", "size", "span"].forEach(function(e) {
  ce[e] = new we(e, 6, !1, e, null, !1, !1);
});
["rowSpan", "start"].forEach(function(e) {
  ce[e] = new we(e, 5, !1, e.toLowerCase(), null, !1, !1);
});
var ju = /[\-:]([a-z])/g;
function Pu(e) {
  return e[1].toUpperCase();
}
"accent-height alignment-baseline arabic-form baseline-shift cap-height clip-path clip-rule color-interpolation color-interpolation-filters color-profile color-rendering dominant-baseline enable-background fill-opacity fill-rule flood-color flood-opacity font-family font-size font-size-adjust font-stretch font-style font-variant font-weight glyph-name glyph-orientation-horizontal glyph-orientation-vertical horiz-adv-x horiz-origin-x image-rendering letter-spacing lighting-color marker-end marker-mid marker-start overline-position overline-thickness paint-order panose-1 pointer-events rendering-intent shape-rendering stop-color stop-opacity strikethrough-position strikethrough-thickness stroke-dasharray stroke-dashoffset stroke-linecap stroke-linejoin stroke-miterlimit stroke-opacity stroke-width text-anchor text-decoration text-rendering underline-position underline-thickness unicode-bidi unicode-range units-per-em v-alphabetic v-hanging v-ideographic v-mathematical vector-effect vert-adv-y vert-origin-x vert-origin-y word-spacing writing-mode xmlns:xlink x-height".split(" ").forEach(function(e) {
  var t = e.replace(
    ju,
    Pu
  );
  ce[t] = new we(t, 1, !1, e, null, !1, !1);
});
"xlink:actuate xlink:arcrole xlink:role xlink:show xlink:title xlink:type".split(" ").forEach(function(e) {
  var t = e.replace(ju, Pu);
  ce[t] = new we(t, 1, !1, e, "http://www.w3.org/1999/xlink", !1, !1);
});
["xml:base", "xml:lang", "xml:space"].forEach(function(e) {
  var t = e.replace(ju, Pu);
  ce[t] = new we(t, 1, !1, e, "http://www.w3.org/XML/1998/namespace", !1, !1);
});
["tabIndex", "crossOrigin"].forEach(function(e) {
  ce[e] = new we(e, 1, !1, e.toLowerCase(), null, !1, !1);
});
ce.xlinkHref = new we("xlinkHref", 1, !1, "xlink:href", "http://www.w3.org/1999/xlink", !0, !1);
["src", "href", "action", "formAction"].forEach(function(e) {
  ce[e] = new we(e, 1, !1, e.toLowerCase(), null, !0, !0);
});
function zu(e, t, n, r) {
  var l = ce.hasOwnProperty(t) ? ce[t] : null;
  (l !== null ? l.type !== 0 : r || !(2 < t.length) || t[0] !== "o" && t[0] !== "O" || t[1] !== "n" && t[1] !== "N") && (Bf(t, n, l, r) && (n = null), r || l === null ? $f(t) && (n === null ? e.removeAttribute(t) : e.setAttribute(t, "" + n)) : l.mustUseProperty ? e[l.propertyName] = n === null ? l.type === 3 ? !1 : "" : n : (t = l.attributeName, r = l.attributeNamespace, n === null ? e.removeAttribute(t) : (l = l.type, n = l === 3 || l === 4 && n === !0 ? "" : "" + n, r ? e.setAttributeNS(r, t, n) : e.setAttribute(t, n))));
}
var vt = Ff.__SECRET_INTERNALS_DO_NOT_USE_OR_YOU_WILL_BE_FIRED, Tr = Symbol.for("react.element"), on = Symbol.for("react.portal"), sn = Symbol.for("react.fragment"), Lu = Symbol.for("react.strict_mode"), Li = Symbol.for("react.profiler"), sa = Symbol.for("react.provider"), aa = Symbol.for("react.context"), Tu = Symbol.for("react.forward_ref"), Ti = Symbol.for("react.suspense"), Oi = Symbol.for("react.suspense_list"), Ou = Symbol.for("react.memo"), wt = Symbol.for("react.lazy"), ca = Symbol.for("react.offscreen"), Uo = Symbol.iterator;
function An(e) {
  return e === null || typeof e != "object" ? null : (e = Uo && e[Uo] || e["@@iterator"], typeof e == "function" ? e : null);
}
var X = Object.assign, ei;
function Gn(e) {
  if (ei === void 0) try {
    throw Error();
  } catch (n) {
    var t = n.stack.trim().match(/\n( *(at )?)/);
    ei = t && t[1] || "";
  }
  return `
` + ei + e;
}
var ti = !1;
function ni(e, t) {
  if (!e || ti) return "";
  ti = !0;
  var n = Error.prepareStackTrace;
  Error.prepareStackTrace = void 0;
  try {
    if (t) if (t = function() {
      throw Error();
    }, Object.defineProperty(t.prototype, "props", { set: function() {
      throw Error();
    } }), typeof Reflect == "object" && Reflect.construct) {
      try {
        Reflect.construct(t, []);
      } catch (c) {
        var r = c;
      }
      Reflect.construct(e, [], t);
    } else {
      try {
        t.call();
      } catch (c) {
        r = c;
      }
      e.call(t.prototype);
    }
    else {
      try {
        throw Error();
      } catch (c) {
        r = c;
      }
      e();
    }
  } catch (c) {
    if (c && r && typeof c.stack == "string") {
      for (var l = c.stack.split(`
`), i = r.stack.split(`
`), u = l.length - 1, o = i.length - 1; 1 <= u && 0 <= o && l[u] !== i[o]; ) o--;
      for (; 1 <= u && 0 <= o; u--, o--) if (l[u] !== i[o]) {
        if (u !== 1 || o !== 1)
          do
            if (u--, o--, 0 > o || l[u] !== i[o]) {
              var s = `
` + l[u].replace(" at new ", " at ");
              return e.displayName && s.includes("<anonymous>") && (s = s.replace("<anonymous>", e.displayName)), s;
            }
          while (1 <= u && 0 <= o);
        break;
      }
    }
  } finally {
    ti = !1, Error.prepareStackTrace = n;
  }
  return (e = e ? e.displayName || e.name : "") ? Gn(e) : "";
}
function Hf(e) {
  switch (e.tag) {
    case 5:
      return Gn(e.type);
    case 16:
      return Gn("Lazy");
    case 13:
      return Gn("Suspense");
    case 19:
      return Gn("SuspenseList");
    case 0:
    case 2:
    case 15:
      return e = ni(e.type, !1), e;
    case 11:
      return e = ni(e.type.render, !1), e;
    case 1:
      return e = ni(e.type, !0), e;
    default:
      return "";
  }
}
function Di(e) {
  if (e == null) return null;
  if (typeof e == "function") return e.displayName || e.name || null;
  if (typeof e == "string") return e;
  switch (e) {
    case sn:
      return "Fragment";
    case on:
      return "Portal";
    case Li:
      return "Profiler";
    case Lu:
      return "StrictMode";
    case Ti:
      return "Suspense";
    case Oi:
      return "SuspenseList";
  }
  if (typeof e == "object") switch (e.$$typeof) {
    case aa:
      return (e.displayName || "Context") + ".Consumer";
    case sa:
      return (e._context.displayName || "Context") + ".Provider";
    case Tu:
      var t = e.render;
      return e = e.displayName, e || (e = t.displayName || t.name || "", e = e !== "" ? "ForwardRef(" + e + ")" : "ForwardRef"), e;
    case Ou:
      return t = e.displayName || null, t !== null ? t : Di(e.type) || "Memo";
    case wt:
      t = e._payload, e = e._init;
      try {
        return Di(e(t));
      } catch {
      }
  }
  return null;
}
function Wf(e) {
  var t = e.type;
  switch (e.tag) {
    case 24:
      return "Cache";
    case 9:
      return (t.displayName || "Context") + ".Consumer";
    case 10:
      return (t._context.displayName || "Context") + ".Provider";
    case 18:
      return "DehydratedFragment";
    case 11:
      return e = t.render, e = e.displayName || e.name || "", t.displayName || (e !== "" ? "ForwardRef(" + e + ")" : "ForwardRef");
    case 7:
      return "Fragment";
    case 5:
      return t;
    case 4:
      return "Portal";
    case 3:
      return "Root";
    case 6:
      return "Text";
    case 16:
      return Di(t);
    case 8:
      return t === Lu ? "StrictMode" : "Mode";
    case 22:
      return "Offscreen";
    case 12:
      return "Profiler";
    case 21:
      return "Scope";
    case 13:
      return "Suspense";
    case 19:
      return "SuspenseList";
    case 25:
      return "TracingMarker";
    case 1:
    case 0:
    case 17:
    case 2:
    case 14:
    case 15:
      if (typeof t == "function") return t.displayName || t.name || null;
      if (typeof t == "string") return t;
  }
  return null;
}
function Dt(e) {
  switch (typeof e) {
    case "boolean":
    case "number":
    case "string":
    case "undefined":
      return e;
    case "object":
      return e;
    default:
      return "";
  }
}
function fa(e) {
  var t = e.type;
  return (e = e.nodeName) && e.toLowerCase() === "input" && (t === "checkbox" || t === "radio");
}
function Qf(e) {
  var t = fa(e) ? "checked" : "value", n = Object.getOwnPropertyDescriptor(e.constructor.prototype, t), r = "" + e[t];
  if (!e.hasOwnProperty(t) && typeof n < "u" && typeof n.get == "function" && typeof n.set == "function") {
    var l = n.get, i = n.set;
    return Object.defineProperty(e, t, { configurable: !0, get: function() {
      return l.call(this);
    }, set: function(u) {
      r = "" + u, i.call(this, u);
    } }), Object.defineProperty(e, t, { enumerable: n.enumerable }), { getValue: function() {
      return r;
    }, setValue: function(u) {
      r = "" + u;
    }, stopTracking: function() {
      e._valueTracker = null, delete e[t];
    } };
  }
}
function Or(e) {
  e._valueTracker || (e._valueTracker = Qf(e));
}
function da(e) {
  if (!e) return !1;
  var t = e._valueTracker;
  if (!t) return !0;
  var n = t.getValue(), r = "";
  return e && (r = fa(e) ? e.checked ? "true" : "false" : e.value), e = r, e !== n ? (t.setValue(e), !0) : !1;
}
function ul(e) {
  if (e = e || (typeof document < "u" ? document : void 0), typeof e > "u") return null;
  try {
    return e.activeElement || e.body;
  } catch {
    return e.body;
  }
}
function Ii(e, t) {
  var n = t.checked;
  return X({}, t, { defaultChecked: void 0, defaultValue: void 0, value: void 0, checked: n ?? e._wrapperState.initialChecked });
}
function $o(e, t) {
  var n = t.defaultValue == null ? "" : t.defaultValue, r = t.checked != null ? t.checked : t.defaultChecked;
  n = Dt(t.value != null ? t.value : n), e._wrapperState = { initialChecked: r, initialValue: n, controlled: t.type === "checkbox" || t.type === "radio" ? t.checked != null : t.value != null };
}
function pa(e, t) {
  t = t.checked, t != null && zu(e, "checked", t, !1);
}
function Ri(e, t) {
  pa(e, t);
  var n = Dt(t.value), r = t.type;
  if (n != null) r === "number" ? (n === 0 && e.value === "" || e.value != n) && (e.value = "" + n) : e.value !== "" + n && (e.value = "" + n);
  else if (r === "submit" || r === "reset") {
    e.removeAttribute("value");
    return;
  }
  t.hasOwnProperty("value") ? Mi(e, t.type, n) : t.hasOwnProperty("defaultValue") && Mi(e, t.type, Dt(t.defaultValue)), t.checked == null && t.defaultChecked != null && (e.defaultChecked = !!t.defaultChecked);
}
function Ao(e, t, n) {
  if (t.hasOwnProperty("value") || t.hasOwnProperty("defaultValue")) {
    var r = t.type;
    if (!(r !== "submit" && r !== "reset" || t.value !== void 0 && t.value !== null)) return;
    t = "" + e._wrapperState.initialValue, n || t === e.value || (e.value = t), e.defaultValue = t;
  }
  n = e.name, n !== "" && (e.name = ""), e.defaultChecked = !!e._wrapperState.initialChecked, n !== "" && (e.name = n);
}
function Mi(e, t, n) {
  (t !== "number" || ul(e.ownerDocument) !== e) && (n == null ? e.defaultValue = "" + e._wrapperState.initialValue : e.defaultValue !== "" + n && (e.defaultValue = "" + n));
}
var Xn = Array.isArray;
function wn(e, t, n, r) {
  if (e = e.options, t) {
    t = {};
    for (var l = 0; l < n.length; l++) t["$" + n[l]] = !0;
    for (n = 0; n < e.length; n++) l = t.hasOwnProperty("$" + e[n].value), e[n].selected !== l && (e[n].selected = l), l && r && (e[n].defaultSelected = !0);
  } else {
    for (n = "" + Dt(n), t = null, l = 0; l < e.length; l++) {
      if (e[l].value === n) {
        e[l].selected = !0, r && (e[l].defaultSelected = !0);
        return;
      }
      t !== null || e[l].disabled || (t = e[l]);
    }
    t !== null && (t.selected = !0);
  }
}
function Fi(e, t) {
  if (t.dangerouslySetInnerHTML != null) throw Error(w(91));
  return X({}, t, { value: void 0, defaultValue: void 0, children: "" + e._wrapperState.initialValue });
}
function Bo(e, t) {
  var n = t.value;
  if (n == null) {
    if (n = t.children, t = t.defaultValue, n != null) {
      if (t != null) throw Error(w(92));
      if (Xn(n)) {
        if (1 < n.length) throw Error(w(93));
        n = n[0];
      }
      t = n;
    }
    t == null && (t = ""), n = t;
  }
  e._wrapperState = { initialValue: Dt(n) };
}
function ma(e, t) {
  var n = Dt(t.value), r = Dt(t.defaultValue);
  n != null && (n = "" + n, n !== e.value && (e.value = n), t.defaultValue == null && e.defaultValue !== n && (e.defaultValue = n)), r != null && (e.defaultValue = "" + r);
}
function Ho(e) {
  var t = e.textContent;
  t === e._wrapperState.initialValue && t !== "" && t !== null && (e.value = t);
}
function ha(e) {
  switch (e) {
    case "svg":
      return "http://www.w3.org/2000/svg";
    case "math":
      return "http://www.w3.org/1998/Math/MathML";
    default:
      return "http://www.w3.org/1999/xhtml";
  }
}
function Ui(e, t) {
  return e == null || e === "http://www.w3.org/1999/xhtml" ? ha(t) : e === "http://www.w3.org/2000/svg" && t === "foreignObject" ? "http://www.w3.org/1999/xhtml" : e;
}
var Dr, va = function(e) {
  return typeof MSApp < "u" && MSApp.execUnsafeLocalFunction ? function(t, n, r, l) {
    MSApp.execUnsafeLocalFunction(function() {
      return e(t, n, r, l);
    });
  } : e;
}(function(e, t) {
  if (e.namespaceURI !== "http://www.w3.org/2000/svg" || "innerHTML" in e) e.innerHTML = t;
  else {
    for (Dr = Dr || document.createElement("div"), Dr.innerHTML = "<svg>" + t.valueOf().toString() + "</svg>", t = Dr.firstChild; e.firstChild; ) e.removeChild(e.firstChild);
    for (; t.firstChild; ) e.appendChild(t.firstChild);
  }
});
function sr(e, t) {
  if (t) {
    var n = e.firstChild;
    if (n && n === e.lastChild && n.nodeType === 3) {
      n.nodeValue = t;
      return;
    }
  }
  e.textContent = t;
}
var qn = {
  animationIterationCount: !0,
  aspectRatio: !0,
  borderImageOutset: !0,
  borderImageSlice: !0,
  borderImageWidth: !0,
  boxFlex: !0,
  boxFlexGroup: !0,
  boxOrdinalGroup: !0,
  columnCount: !0,
  columns: !0,
  flex: !0,
  flexGrow: !0,
  flexPositive: !0,
  flexShrink: !0,
  flexNegative: !0,
  flexOrder: !0,
  gridArea: !0,
  gridRow: !0,
  gridRowEnd: !0,
  gridRowSpan: !0,
  gridRowStart: !0,
  gridColumn: !0,
  gridColumnEnd: !0,
  gridColumnSpan: !0,
  gridColumnStart: !0,
  fontWeight: !0,
  lineClamp: !0,
  lineHeight: !0,
  opacity: !0,
  order: !0,
  orphans: !0,
  tabSize: !0,
  widows: !0,
  zIndex: !0,
  zoom: !0,
  fillOpacity: !0,
  floodOpacity: !0,
  stopOpacity: !0,
  strokeDasharray: !0,
  strokeDashoffset: !0,
  strokeMiterlimit: !0,
  strokeOpacity: !0,
  strokeWidth: !0
}, Vf = ["Webkit", "ms", "Moz", "O"];
Object.keys(qn).forEach(function(e) {
  Vf.forEach(function(t) {
    t = t + e.charAt(0).toUpperCase() + e.substring(1), qn[t] = qn[e];
  });
});
function ya(e, t, n) {
  return t == null || typeof t == "boolean" || t === "" ? "" : n || typeof t != "number" || t === 0 || qn.hasOwnProperty(e) && qn[e] ? ("" + t).trim() : t + "px";
}
function ga(e, t) {
  e = e.style;
  for (var n in t) if (t.hasOwnProperty(n)) {
    var r = n.indexOf("--") === 0, l = ya(n, t[n], r);
    n === "float" && (n = "cssFloat"), r ? e.setProperty(n, l) : e[n] = l;
  }
}
var Kf = X({ menuitem: !0 }, { area: !0, base: !0, br: !0, col: !0, embed: !0, hr: !0, img: !0, input: !0, keygen: !0, link: !0, meta: !0, param: !0, source: !0, track: !0, wbr: !0 });
function $i(e, t) {
  if (t) {
    if (Kf[e] && (t.children != null || t.dangerouslySetInnerHTML != null)) throw Error(w(137, e));
    if (t.dangerouslySetInnerHTML != null) {
      if (t.children != null) throw Error(w(60));
      if (typeof t.dangerouslySetInnerHTML != "object" || !("__html" in t.dangerouslySetInnerHTML)) throw Error(w(61));
    }
    if (t.style != null && typeof t.style != "object") throw Error(w(62));
  }
}
function Ai(e, t) {
  if (e.indexOf("-") === -1) return typeof t.is == "string";
  switch (e) {
    case "annotation-xml":
    case "color-profile":
    case "font-face":
    case "font-face-src":
    case "font-face-uri":
    case "font-face-format":
    case "font-face-name":
    case "missing-glyph":
      return !1;
    default:
      return !0;
  }
}
var Bi = null;
function Du(e) {
  return e = e.target || e.srcElement || window, e.correspondingUseElement && (e = e.correspondingUseElement), e.nodeType === 3 ? e.parentNode : e;
}
var Hi = null, Sn = null, kn = null;
function Wo(e) {
  if (e = jr(e)) {
    if (typeof Hi != "function") throw Error(w(280));
    var t = e.stateNode;
    t && (t = Rl(t), Hi(e.stateNode, e.type, t));
  }
}
function wa(e) {
  Sn ? kn ? kn.push(e) : kn = [e] : Sn = e;
}
function Sa() {
  if (Sn) {
    var e = Sn, t = kn;
    if (kn = Sn = null, Wo(e), t) for (e = 0; e < t.length; e++) Wo(t[e]);
  }
}
function ka(e, t) {
  return e(t);
}
function _a() {
}
var ri = !1;
function Ea(e, t, n) {
  if (ri) return e(t, n);
  ri = !0;
  try {
    return ka(e, t, n);
  } finally {
    ri = !1, (Sn !== null || kn !== null) && (_a(), Sa());
  }
}
function ar(e, t) {
  var n = e.stateNode;
  if (n === null) return null;
  var r = Rl(n);
  if (r === null) return null;
  n = r[t];
  e: switch (t) {
    case "onClick":
    case "onClickCapture":
    case "onDoubleClick":
    case "onDoubleClickCapture":
    case "onMouseDown":
    case "onMouseDownCapture":
    case "onMouseMove":
    case "onMouseMoveCapture":
    case "onMouseUp":
    case "onMouseUpCapture":
    case "onMouseEnter":
      (r = !r.disabled) || (e = e.type, r = !(e === "button" || e === "input" || e === "select" || e === "textarea")), e = !r;
      break e;
    default:
      e = !1;
  }
  if (e) return null;
  if (n && typeof n != "function") throw Error(w(231, t, typeof n));
  return n;
}
var Wi = !1;
if (dt) try {
  var Bn = {};
  Object.defineProperty(Bn, "passive", { get: function() {
    Wi = !0;
  } }), window.addEventListener("test", Bn, Bn), window.removeEventListener("test", Bn, Bn);
} catch {
  Wi = !1;
}
function Yf(e, t, n, r, l, i, u, o, s) {
  var c = Array.prototype.slice.call(arguments, 3);
  try {
    t.apply(n, c);
  } catch (v) {
    this.onError(v);
  }
}
var bn = !1, ol = null, sl = !1, Qi = null, Gf = { onError: function(e) {
  bn = !0, ol = e;
} };
function Xf(e, t, n, r, l, i, u, o, s) {
  bn = !1, ol = null, Yf.apply(Gf, arguments);
}
function Zf(e, t, n, r, l, i, u, o, s) {
  if (Xf.apply(this, arguments), bn) {
    if (bn) {
      var c = ol;
      bn = !1, ol = null;
    } else throw Error(w(198));
    sl || (sl = !0, Qi = c);
  }
}
function en(e) {
  var t = e, n = e;
  if (e.alternate) for (; t.return; ) t = t.return;
  else {
    e = t;
    do
      t = e, t.flags & 4098 && (n = t.return), e = t.return;
    while (e);
  }
  return t.tag === 3 ? n : null;
}
function xa(e) {
  if (e.tag === 13) {
    var t = e.memoizedState;
    if (t === null && (e = e.alternate, e !== null && (t = e.memoizedState)), t !== null) return t.dehydrated;
  }
  return null;
}
function Qo(e) {
  if (en(e) !== e) throw Error(w(188));
}
function Jf(e) {
  var t = e.alternate;
  if (!t) {
    if (t = en(e), t === null) throw Error(w(188));
    return t !== e ? null : e;
  }
  for (var n = e, r = t; ; ) {
    var l = n.return;
    if (l === null) break;
    var i = l.alternate;
    if (i === null) {
      if (r = l.return, r !== null) {
        n = r;
        continue;
      }
      break;
    }
    if (l.child === i.child) {
      for (i = l.child; i; ) {
        if (i === n) return Qo(l), e;
        if (i === r) return Qo(l), t;
        i = i.sibling;
      }
      throw Error(w(188));
    }
    if (n.return !== r.return) n = l, r = i;
    else {
      for (var u = !1, o = l.child; o; ) {
        if (o === n) {
          u = !0, n = l, r = i;
          break;
        }
        if (o === r) {
          u = !0, r = l, n = i;
          break;
        }
        o = o.sibling;
      }
      if (!u) {
        for (o = i.child; o; ) {
          if (o === n) {
            u = !0, n = i, r = l;
            break;
          }
          if (o === r) {
            u = !0, r = i, n = l;
            break;
          }
          o = o.sibling;
        }
        if (!u) throw Error(w(189));
      }
    }
    if (n.alternate !== r) throw Error(w(190));
  }
  if (n.tag !== 3) throw Error(w(188));
  return n.stateNode.current === n ? e : t;
}
function Ca(e) {
  return e = Jf(e), e !== null ? Na(e) : null;
}
function Na(e) {
  if (e.tag === 5 || e.tag === 6) return e;
  for (e = e.child; e !== null; ) {
    var t = Na(e);
    if (t !== null) return t;
    e = e.sibling;
  }
  return null;
}
var ja = Le.unstable_scheduleCallback, Vo = Le.unstable_cancelCallback, qf = Le.unstable_shouldYield, bf = Le.unstable_requestPaint, ee = Le.unstable_now, ed = Le.unstable_getCurrentPriorityLevel, Iu = Le.unstable_ImmediatePriority, Pa = Le.unstable_UserBlockingPriority, al = Le.unstable_NormalPriority, td = Le.unstable_LowPriority, za = Le.unstable_IdlePriority, Tl = null, tt = null;
function nd(e) {
  if (tt && typeof tt.onCommitFiberRoot == "function") try {
    tt.onCommitFiberRoot(Tl, e, void 0, (e.current.flags & 128) === 128);
  } catch {
  }
}
var Ge = Math.clz32 ? Math.clz32 : id, rd = Math.log, ld = Math.LN2;
function id(e) {
  return e >>>= 0, e === 0 ? 32 : 31 - (rd(e) / ld | 0) | 0;
}
var Ir = 64, Rr = 4194304;
function Zn(e) {
  switch (e & -e) {
    case 1:
      return 1;
    case 2:
      return 2;
    case 4:
      return 4;
    case 8:
      return 8;
    case 16:
      return 16;
    case 32:
      return 32;
    case 64:
    case 128:
    case 256:
    case 512:
    case 1024:
    case 2048:
    case 4096:
    case 8192:
    case 16384:
    case 32768:
    case 65536:
    case 131072:
    case 262144:
    case 524288:
    case 1048576:
    case 2097152:
      return e & 4194240;
    case 4194304:
    case 8388608:
    case 16777216:
    case 33554432:
    case 67108864:
      return e & 130023424;
    case 134217728:
      return 134217728;
    case 268435456:
      return 268435456;
    case 536870912:
      return 536870912;
    case 1073741824:
      return 1073741824;
    default:
      return e;
  }
}
function cl(e, t) {
  var n = e.pendingLanes;
  if (n === 0) return 0;
  var r = 0, l = e.suspendedLanes, i = e.pingedLanes, u = n & 268435455;
  if (u !== 0) {
    var o = u & ~l;
    o !== 0 ? r = Zn(o) : (i &= u, i !== 0 && (r = Zn(i)));
  } else u = n & ~l, u !== 0 ? r = Zn(u) : i !== 0 && (r = Zn(i));
  if (r === 0) return 0;
  if (t !== 0 && t !== r && !(t & l) && (l = r & -r, i = t & -t, l >= i || l === 16 && (i & 4194240) !== 0)) return t;
  if (r & 4 && (r |= n & 16), t = e.entangledLanes, t !== 0) for (e = e.entanglements, t &= r; 0 < t; ) n = 31 - Ge(t), l = 1 << n, r |= e[n], t &= ~l;
  return r;
}
function ud(e, t) {
  switch (e) {
    case 1:
    case 2:
    case 4:
      return t + 250;
    case 8:
    case 16:
    case 32:
    case 64:
    case 128:
    case 256:
    case 512:
    case 1024:
    case 2048:
    case 4096:
    case 8192:
    case 16384:
    case 32768:
    case 65536:
    case 131072:
    case 262144:
    case 524288:
    case 1048576:
    case 2097152:
      return t + 5e3;
    case 4194304:
    case 8388608:
    case 16777216:
    case 33554432:
    case 67108864:
      return -1;
    case 134217728:
    case 268435456:
    case 536870912:
    case 1073741824:
      return -1;
    default:
      return -1;
  }
}
function od(e, t) {
  for (var n = e.suspendedLanes, r = e.pingedLanes, l = e.expirationTimes, i = e.pendingLanes; 0 < i; ) {
    var u = 31 - Ge(i), o = 1 << u, s = l[u];
    s === -1 ? (!(o & n) || o & r) && (l[u] = ud(o, t)) : s <= t && (e.expiredLanes |= o), i &= ~o;
  }
}
function Vi(e) {
  return e = e.pendingLanes & -1073741825, e !== 0 ? e : e & 1073741824 ? 1073741824 : 0;
}
function La() {
  var e = Ir;
  return Ir <<= 1, !(Ir & 4194240) && (Ir = 64), e;
}
function li(e) {
  for (var t = [], n = 0; 31 > n; n++) t.push(e);
  return t;
}
function Cr(e, t, n) {
  e.pendingLanes |= t, t !== 536870912 && (e.suspendedLanes = 0, e.pingedLanes = 0), e = e.eventTimes, t = 31 - Ge(t), e[t] = n;
}
function sd(e, t) {
  var n = e.pendingLanes & ~t;
  e.pendingLanes = t, e.suspendedLanes = 0, e.pingedLanes = 0, e.expiredLanes &= t, e.mutableReadLanes &= t, e.entangledLanes &= t, t = e.entanglements;
  var r = e.eventTimes;
  for (e = e.expirationTimes; 0 < n; ) {
    var l = 31 - Ge(n), i = 1 << l;
    t[l] = 0, r[l] = -1, e[l] = -1, n &= ~i;
  }
}
function Ru(e, t) {
  var n = e.entangledLanes |= t;
  for (e = e.entanglements; n; ) {
    var r = 31 - Ge(n), l = 1 << r;
    l & t | e[r] & t && (e[r] |= t), n &= ~l;
  }
}
var $ = 0;
function Ta(e) {
  return e &= -e, 1 < e ? 4 < e ? e & 268435455 ? 16 : 536870912 : 4 : 1;
}
var Oa, Mu, Da, Ia, Ra, Ki = !1, Mr = [], Ct = null, Nt = null, jt = null, cr = /* @__PURE__ */ new Map(), fr = /* @__PURE__ */ new Map(), kt = [], ad = "mousedown mouseup touchcancel touchend touchstart auxclick dblclick pointercancel pointerdown pointerup dragend dragstart drop compositionend compositionstart keydown keypress keyup input textInput copy cut paste click change contextmenu reset submit".split(" ");
function Ko(e, t) {
  switch (e) {
    case "focusin":
    case "focusout":
      Ct = null;
      break;
    case "dragenter":
    case "dragleave":
      Nt = null;
      break;
    case "mouseover":
    case "mouseout":
      jt = null;
      break;
    case "pointerover":
    case "pointerout":
      cr.delete(t.pointerId);
      break;
    case "gotpointercapture":
    case "lostpointercapture":
      fr.delete(t.pointerId);
  }
}
function Hn(e, t, n, r, l, i) {
  return e === null || e.nativeEvent !== i ? (e = { blockedOn: t, domEventName: n, eventSystemFlags: r, nativeEvent: i, targetContainers: [l] }, t !== null && (t = jr(t), t !== null && Mu(t)), e) : (e.eventSystemFlags |= r, t = e.targetContainers, l !== null && t.indexOf(l) === -1 && t.push(l), e);
}
function cd(e, t, n, r, l) {
  switch (t) {
    case "focusin":
      return Ct = Hn(Ct, e, t, n, r, l), !0;
    case "dragenter":
      return Nt = Hn(Nt, e, t, n, r, l), !0;
    case "mouseover":
      return jt = Hn(jt, e, t, n, r, l), !0;
    case "pointerover":
      var i = l.pointerId;
      return cr.set(i, Hn(cr.get(i) || null, e, t, n, r, l)), !0;
    case "gotpointercapture":
      return i = l.pointerId, fr.set(i, Hn(fr.get(i) || null, e, t, n, r, l)), !0;
  }
  return !1;
}
function Ma(e) {
  var t = Wt(e.target);
  if (t !== null) {
    var n = en(t);
    if (n !== null) {
      if (t = n.tag, t === 13) {
        if (t = xa(n), t !== null) {
          e.blockedOn = t, Ra(e.priority, function() {
            Da(n);
          });
          return;
        }
      } else if (t === 3 && n.stateNode.current.memoizedState.isDehydrated) {
        e.blockedOn = n.tag === 3 ? n.stateNode.containerInfo : null;
        return;
      }
    }
  }
  e.blockedOn = null;
}
function Xr(e) {
  if (e.blockedOn !== null) return !1;
  for (var t = e.targetContainers; 0 < t.length; ) {
    var n = Yi(e.domEventName, e.eventSystemFlags, t[0], e.nativeEvent);
    if (n === null) {
      n = e.nativeEvent;
      var r = new n.constructor(n.type, n);
      Bi = r, n.target.dispatchEvent(r), Bi = null;
    } else return t = jr(n), t !== null && Mu(t), e.blockedOn = n, !1;
    t.shift();
  }
  return !0;
}
function Yo(e, t, n) {
  Xr(e) && n.delete(t);
}
function fd() {
  Ki = !1, Ct !== null && Xr(Ct) && (Ct = null), Nt !== null && Xr(Nt) && (Nt = null), jt !== null && Xr(jt) && (jt = null), cr.forEach(Yo), fr.forEach(Yo);
}
function Wn(e, t) {
  e.blockedOn === t && (e.blockedOn = null, Ki || (Ki = !0, Le.unstable_scheduleCallback(Le.unstable_NormalPriority, fd)));
}
function dr(e) {
  function t(l) {
    return Wn(l, e);
  }
  if (0 < Mr.length) {
    Wn(Mr[0], e);
    for (var n = 1; n < Mr.length; n++) {
      var r = Mr[n];
      r.blockedOn === e && (r.blockedOn = null);
    }
  }
  for (Ct !== null && Wn(Ct, e), Nt !== null && Wn(Nt, e), jt !== null && Wn(jt, e), cr.forEach(t), fr.forEach(t), n = 0; n < kt.length; n++) r = kt[n], r.blockedOn === e && (r.blockedOn = null);
  for (; 0 < kt.length && (n = kt[0], n.blockedOn === null); ) Ma(n), n.blockedOn === null && kt.shift();
}
var _n = vt.ReactCurrentBatchConfig, fl = !0;
function dd(e, t, n, r) {
  var l = $, i = _n.transition;
  _n.transition = null;
  try {
    $ = 1, Fu(e, t, n, r);
  } finally {
    $ = l, _n.transition = i;
  }
}
function pd(e, t, n, r) {
  var l = $, i = _n.transition;
  _n.transition = null;
  try {
    $ = 4, Fu(e, t, n, r);
  } finally {
    $ = l, _n.transition = i;
  }
}
function Fu(e, t, n, r) {
  if (fl) {
    var l = Yi(e, t, n, r);
    if (l === null) mi(e, t, r, dl, n), Ko(e, r);
    else if (cd(l, e, t, n, r)) r.stopPropagation();
    else if (Ko(e, r), t & 4 && -1 < ad.indexOf(e)) {
      for (; l !== null; ) {
        var i = jr(l);
        if (i !== null && Oa(i), i = Yi(e, t, n, r), i === null && mi(e, t, r, dl, n), i === l) break;
        l = i;
      }
      l !== null && r.stopPropagation();
    } else mi(e, t, r, null, n);
  }
}
var dl = null;
function Yi(e, t, n, r) {
  if (dl = null, e = Du(r), e = Wt(e), e !== null) if (t = en(e), t === null) e = null;
  else if (n = t.tag, n === 13) {
    if (e = xa(t), e !== null) return e;
    e = null;
  } else if (n === 3) {
    if (t.stateNode.current.memoizedState.isDehydrated) return t.tag === 3 ? t.stateNode.containerInfo : null;
    e = null;
  } else t !== e && (e = null);
  return dl = e, null;
}
function Fa(e) {
  switch (e) {
    case "cancel":
    case "click":
    case "close":
    case "contextmenu":
    case "copy":
    case "cut":
    case "auxclick":
    case "dblclick":
    case "dragend":
    case "dragstart":
    case "drop":
    case "focusin":
    case "focusout":
    case "input":
    case "invalid":
    case "keydown":
    case "keypress":
    case "keyup":
    case "mousedown":
    case "mouseup":
    case "paste":
    case "pause":
    case "play":
    case "pointercancel":
    case "pointerdown":
    case "pointerup":
    case "ratechange":
    case "reset":
    case "resize":
    case "seeked":
    case "submit":
    case "touchcancel":
    case "touchend":
    case "touchstart":
    case "volumechange":
    case "change":
    case "selectionchange":
    case "textInput":
    case "compositionstart":
    case "compositionend":
    case "compositionupdate":
    case "beforeblur":
    case "afterblur":
    case "beforeinput":
    case "blur":
    case "fullscreenchange":
    case "focus":
    case "hashchange":
    case "popstate":
    case "select":
    case "selectstart":
      return 1;
    case "drag":
    case "dragenter":
    case "dragexit":
    case "dragleave":
    case "dragover":
    case "mousemove":
    case "mouseout":
    case "mouseover":
    case "pointermove":
    case "pointerout":
    case "pointerover":
    case "scroll":
    case "toggle":
    case "touchmove":
    case "wheel":
    case "mouseenter":
    case "mouseleave":
    case "pointerenter":
    case "pointerleave":
      return 4;
    case "message":
      switch (ed()) {
        case Iu:
          return 1;
        case Pa:
          return 4;
        case al:
        case td:
          return 16;
        case za:
          return 536870912;
        default:
          return 16;
      }
    default:
      return 16;
  }
}
var Et = null, Uu = null, Zr = null;
function Ua() {
  if (Zr) return Zr;
  var e, t = Uu, n = t.length, r, l = "value" in Et ? Et.value : Et.textContent, i = l.length;
  for (e = 0; e < n && t[e] === l[e]; e++) ;
  var u = n - e;
  for (r = 1; r <= u && t[n - r] === l[i - r]; r++) ;
  return Zr = l.slice(e, 1 < r ? 1 - r : void 0);
}
function Jr(e) {
  var t = e.keyCode;
  return "charCode" in e ? (e = e.charCode, e === 0 && t === 13 && (e = 13)) : e = t, e === 10 && (e = 13), 32 <= e || e === 13 ? e : 0;
}
function Fr() {
  return !0;
}
function Go() {
  return !1;
}
function Oe(e) {
  function t(n, r, l, i, u) {
    this._reactName = n, this._targetInst = l, this.type = r, this.nativeEvent = i, this.target = u, this.currentTarget = null;
    for (var o in e) e.hasOwnProperty(o) && (n = e[o], this[o] = n ? n(i) : i[o]);
    return this.isDefaultPrevented = (i.defaultPrevented != null ? i.defaultPrevented : i.returnValue === !1) ? Fr : Go, this.isPropagationStopped = Go, this;
  }
  return X(t.prototype, { preventDefault: function() {
    this.defaultPrevented = !0;
    var n = this.nativeEvent;
    n && (n.preventDefault ? n.preventDefault() : typeof n.returnValue != "unknown" && (n.returnValue = !1), this.isDefaultPrevented = Fr);
  }, stopPropagation: function() {
    var n = this.nativeEvent;
    n && (n.stopPropagation ? n.stopPropagation() : typeof n.cancelBubble != "unknown" && (n.cancelBubble = !0), this.isPropagationStopped = Fr);
  }, persist: function() {
  }, isPersistent: Fr }), t;
}
var Dn = { eventPhase: 0, bubbles: 0, cancelable: 0, timeStamp: function(e) {
  return e.timeStamp || Date.now();
}, defaultPrevented: 0, isTrusted: 0 }, $u = Oe(Dn), Nr = X({}, Dn, { view: 0, detail: 0 }), md = Oe(Nr), ii, ui, Qn, Ol = X({}, Nr, { screenX: 0, screenY: 0, clientX: 0, clientY: 0, pageX: 0, pageY: 0, ctrlKey: 0, shiftKey: 0, altKey: 0, metaKey: 0, getModifierState: Au, button: 0, buttons: 0, relatedTarget: function(e) {
  return e.relatedTarget === void 0 ? e.fromElement === e.srcElement ? e.toElement : e.fromElement : e.relatedTarget;
}, movementX: function(e) {
  return "movementX" in e ? e.movementX : (e !== Qn && (Qn && e.type === "mousemove" ? (ii = e.screenX - Qn.screenX, ui = e.screenY - Qn.screenY) : ui = ii = 0, Qn = e), ii);
}, movementY: function(e) {
  return "movementY" in e ? e.movementY : ui;
} }), Xo = Oe(Ol), hd = X({}, Ol, { dataTransfer: 0 }), vd = Oe(hd), yd = X({}, Nr, { relatedTarget: 0 }), oi = Oe(yd), gd = X({}, Dn, { animationName: 0, elapsedTime: 0, pseudoElement: 0 }), wd = Oe(gd), Sd = X({}, Dn, { clipboardData: function(e) {
  return "clipboardData" in e ? e.clipboardData : window.clipboardData;
} }), kd = Oe(Sd), _d = X({}, Dn, { data: 0 }), Zo = Oe(_d), Ed = {
  Esc: "Escape",
  Spacebar: " ",
  Left: "ArrowLeft",
  Up: "ArrowUp",
  Right: "ArrowRight",
  Down: "ArrowDown",
  Del: "Delete",
  Win: "OS",
  Menu: "ContextMenu",
  Apps: "ContextMenu",
  Scroll: "ScrollLock",
  MozPrintableKey: "Unidentified"
}, xd = {
  8: "Backspace",
  9: "Tab",
  12: "Clear",
  13: "Enter",
  16: "Shift",
  17: "Control",
  18: "Alt",
  19: "Pause",
  20: "CapsLock",
  27: "Escape",
  32: " ",
  33: "PageUp",
  34: "PageDown",
  35: "End",
  36: "Home",
  37: "ArrowLeft",
  38: "ArrowUp",
  39: "ArrowRight",
  40: "ArrowDown",
  45: "Insert",
  46: "Delete",
  112: "F1",
  113: "F2",
  114: "F3",
  115: "F4",
  116: "F5",
  117: "F6",
  118: "F7",
  119: "F8",
  120: "F9",
  121: "F10",
  122: "F11",
  123: "F12",
  144: "NumLock",
  145: "ScrollLock",
  224: "Meta"
}, Cd = { Alt: "altKey", Control: "ctrlKey", Meta: "metaKey", Shift: "shiftKey" };
function Nd(e) {
  var t = this.nativeEvent;
  return t.getModifierState ? t.getModifierState(e) : (e = Cd[e]) ? !!t[e] : !1;
}
function Au() {
  return Nd;
}
var jd = X({}, Nr, { key: function(e) {
  if (e.key) {
    var t = Ed[e.key] || e.key;
    if (t !== "Unidentified") return t;
  }
  return e.type === "keypress" ? (e = Jr(e), e === 13 ? "Enter" : String.fromCharCode(e)) : e.type === "keydown" || e.type === "keyup" ? xd[e.keyCode] || "Unidentified" : "";
}, code: 0, location: 0, ctrlKey: 0, shiftKey: 0, altKey: 0, metaKey: 0, repeat: 0, locale: 0, getModifierState: Au, charCode: function(e) {
  return e.type === "keypress" ? Jr(e) : 0;
}, keyCode: function(e) {
  return e.type === "keydown" || e.type === "keyup" ? e.keyCode : 0;
}, which: function(e) {
  return e.type === "keypress" ? Jr(e) : e.type === "keydown" || e.type === "keyup" ? e.keyCode : 0;
} }), Pd = Oe(jd), zd = X({}, Ol, { pointerId: 0, width: 0, height: 0, pressure: 0, tangentialPressure: 0, tiltX: 0, tiltY: 0, twist: 0, pointerType: 0, isPrimary: 0 }), Jo = Oe(zd), Ld = X({}, Nr, { touches: 0, targetTouches: 0, changedTouches: 0, altKey: 0, metaKey: 0, ctrlKey: 0, shiftKey: 0, getModifierState: Au }), Td = Oe(Ld), Od = X({}, Dn, { propertyName: 0, elapsedTime: 0, pseudoElement: 0 }), Dd = Oe(Od), Id = X({}, Ol, {
  deltaX: function(e) {
    return "deltaX" in e ? e.deltaX : "wheelDeltaX" in e ? -e.wheelDeltaX : 0;
  },
  deltaY: function(e) {
    return "deltaY" in e ? e.deltaY : "wheelDeltaY" in e ? -e.wheelDeltaY : "wheelDelta" in e ? -e.wheelDelta : 0;
  },
  deltaZ: 0,
  deltaMode: 0
}), Rd = Oe(Id), Md = [9, 13, 27, 32], Bu = dt && "CompositionEvent" in window, er = null;
dt && "documentMode" in document && (er = document.documentMode);
var Fd = dt && "TextEvent" in window && !er, $a = dt && (!Bu || er && 8 < er && 11 >= er), qo = " ", bo = !1;
function Aa(e, t) {
  switch (e) {
    case "keyup":
      return Md.indexOf(t.keyCode) !== -1;
    case "keydown":
      return t.keyCode !== 229;
    case "keypress":
    case "mousedown":
    case "focusout":
      return !0;
    default:
      return !1;
  }
}
function Ba(e) {
  return e = e.detail, typeof e == "object" && "data" in e ? e.data : null;
}
var an = !1;
function Ud(e, t) {
  switch (e) {
    case "compositionend":
      return Ba(t);
    case "keypress":
      return t.which !== 32 ? null : (bo = !0, qo);
    case "textInput":
      return e = t.data, e === qo && bo ? null : e;
    default:
      return null;
  }
}
function $d(e, t) {
  if (an) return e === "compositionend" || !Bu && Aa(e, t) ? (e = Ua(), Zr = Uu = Et = null, an = !1, e) : null;
  switch (e) {
    case "paste":
      return null;
    case "keypress":
      if (!(t.ctrlKey || t.altKey || t.metaKey) || t.ctrlKey && t.altKey) {
        if (t.char && 1 < t.char.length) return t.char;
        if (t.which) return String.fromCharCode(t.which);
      }
      return null;
    case "compositionend":
      return $a && t.locale !== "ko" ? null : t.data;
    default:
      return null;
  }
}
var Ad = { color: !0, date: !0, datetime: !0, "datetime-local": !0, email: !0, month: !0, number: !0, password: !0, range: !0, search: !0, tel: !0, text: !0, time: !0, url: !0, week: !0 };
function es(e) {
  var t = e && e.nodeName && e.nodeName.toLowerCase();
  return t === "input" ? !!Ad[e.type] : t === "textarea";
}
function Ha(e, t, n, r) {
  wa(r), t = pl(t, "onChange"), 0 < t.length && (n = new $u("onChange", "change", null, n, r), e.push({ event: n, listeners: t }));
}
var tr = null, pr = null;
function Bd(e) {
  ba(e, 0);
}
function Dl(e) {
  var t = dn(e);
  if (da(t)) return e;
}
function Hd(e, t) {
  if (e === "change") return t;
}
var Wa = !1;
if (dt) {
  var si;
  if (dt) {
    var ai = "oninput" in document;
    if (!ai) {
      var ts = document.createElement("div");
      ts.setAttribute("oninput", "return;"), ai = typeof ts.oninput == "function";
    }
    si = ai;
  } else si = !1;
  Wa = si && (!document.documentMode || 9 < document.documentMode);
}
function ns() {
  tr && (tr.detachEvent("onpropertychange", Qa), pr = tr = null);
}
function Qa(e) {
  if (e.propertyName === "value" && Dl(pr)) {
    var t = [];
    Ha(t, pr, e, Du(e)), Ea(Bd, t);
  }
}
function Wd(e, t, n) {
  e === "focusin" ? (ns(), tr = t, pr = n, tr.attachEvent("onpropertychange", Qa)) : e === "focusout" && ns();
}
function Qd(e) {
  if (e === "selectionchange" || e === "keyup" || e === "keydown") return Dl(pr);
}
function Vd(e, t) {
  if (e === "click") return Dl(t);
}
function Kd(e, t) {
  if (e === "input" || e === "change") return Dl(t);
}
function Yd(e, t) {
  return e === t && (e !== 0 || 1 / e === 1 / t) || e !== e && t !== t;
}
var Ze = typeof Object.is == "function" ? Object.is : Yd;
function mr(e, t) {
  if (Ze(e, t)) return !0;
  if (typeof e != "object" || e === null || typeof t != "object" || t === null) return !1;
  var n = Object.keys(e), r = Object.keys(t);
  if (n.length !== r.length) return !1;
  for (r = 0; r < n.length; r++) {
    var l = n[r];
    if (!zi.call(t, l) || !Ze(e[l], t[l])) return !1;
  }
  return !0;
}
function rs(e) {
  for (; e && e.firstChild; ) e = e.firstChild;
  return e;
}
function ls(e, t) {
  var n = rs(e);
  e = 0;
  for (var r; n; ) {
    if (n.nodeType === 3) {
      if (r = e + n.textContent.length, e <= t && r >= t) return { node: n, offset: t - e };
      e = r;
    }
    e: {
      for (; n; ) {
        if (n.nextSibling) {
          n = n.nextSibling;
          break e;
        }
        n = n.parentNode;
      }
      n = void 0;
    }
    n = rs(n);
  }
}
function Va(e, t) {
  return e && t ? e === t ? !0 : e && e.nodeType === 3 ? !1 : t && t.nodeType === 3 ? Va(e, t.parentNode) : "contains" in e ? e.contains(t) : e.compareDocumentPosition ? !!(e.compareDocumentPosition(t) & 16) : !1 : !1;
}
function Ka() {
  for (var e = window, t = ul(); t instanceof e.HTMLIFrameElement; ) {
    try {
      var n = typeof t.contentWindow.location.href == "string";
    } catch {
      n = !1;
    }
    if (n) e = t.contentWindow;
    else break;
    t = ul(e.document);
  }
  return t;
}
function Hu(e) {
  var t = e && e.nodeName && e.nodeName.toLowerCase();
  return t && (t === "input" && (e.type === "text" || e.type === "search" || e.type === "tel" || e.type === "url" || e.type === "password") || t === "textarea" || e.contentEditable === "true");
}
function Gd(e) {
  var t = Ka(), n = e.focusedElem, r = e.selectionRange;
  if (t !== n && n && n.ownerDocument && Va(n.ownerDocument.documentElement, n)) {
    if (r !== null && Hu(n)) {
      if (t = r.start, e = r.end, e === void 0 && (e = t), "selectionStart" in n) n.selectionStart = t, n.selectionEnd = Math.min(e, n.value.length);
      else if (e = (t = n.ownerDocument || document) && t.defaultView || window, e.getSelection) {
        e = e.getSelection();
        var l = n.textContent.length, i = Math.min(r.start, l);
        r = r.end === void 0 ? i : Math.min(r.end, l), !e.extend && i > r && (l = r, r = i, i = l), l = ls(n, i);
        var u = ls(
          n,
          r
        );
        l && u && (e.rangeCount !== 1 || e.anchorNode !== l.node || e.anchorOffset !== l.offset || e.focusNode !== u.node || e.focusOffset !== u.offset) && (t = t.createRange(), t.setStart(l.node, l.offset), e.removeAllRanges(), i > r ? (e.addRange(t), e.extend(u.node, u.offset)) : (t.setEnd(u.node, u.offset), e.addRange(t)));
      }
    }
    for (t = [], e = n; e = e.parentNode; ) e.nodeType === 1 && t.push({ element: e, left: e.scrollLeft, top: e.scrollTop });
    for (typeof n.focus == "function" && n.focus(), n = 0; n < t.length; n++) e = t[n], e.element.scrollLeft = e.left, e.element.scrollTop = e.top;
  }
}
var Xd = dt && "documentMode" in document && 11 >= document.documentMode, cn = null, Gi = null, nr = null, Xi = !1;
function is(e, t, n) {
  var r = n.window === n ? n.document : n.nodeType === 9 ? n : n.ownerDocument;
  Xi || cn == null || cn !== ul(r) || (r = cn, "selectionStart" in r && Hu(r) ? r = { start: r.selectionStart, end: r.selectionEnd } : (r = (r.ownerDocument && r.ownerDocument.defaultView || window).getSelection(), r = { anchorNode: r.anchorNode, anchorOffset: r.anchorOffset, focusNode: r.focusNode, focusOffset: r.focusOffset }), nr && mr(nr, r) || (nr = r, r = pl(Gi, "onSelect"), 0 < r.length && (t = new $u("onSelect", "select", null, t, n), e.push({ event: t, listeners: r }), t.target = cn)));
}
function Ur(e, t) {
  var n = {};
  return n[e.toLowerCase()] = t.toLowerCase(), n["Webkit" + e] = "webkit" + t, n["Moz" + e] = "moz" + t, n;
}
var fn = { animationend: Ur("Animation", "AnimationEnd"), animationiteration: Ur("Animation", "AnimationIteration"), animationstart: Ur("Animation", "AnimationStart"), transitionend: Ur("Transition", "TransitionEnd") }, ci = {}, Ya = {};
dt && (Ya = document.createElement("div").style, "AnimationEvent" in window || (delete fn.animationend.animation, delete fn.animationiteration.animation, delete fn.animationstart.animation), "TransitionEvent" in window || delete fn.transitionend.transition);
function Il(e) {
  if (ci[e]) return ci[e];
  if (!fn[e]) return e;
  var t = fn[e], n;
  for (n in t) if (t.hasOwnProperty(n) && n in Ya) return ci[e] = t[n];
  return e;
}
var Ga = Il("animationend"), Xa = Il("animationiteration"), Za = Il("animationstart"), Ja = Il("transitionend"), qa = /* @__PURE__ */ new Map(), us = "abort auxClick cancel canPlay canPlayThrough click close contextMenu copy cut drag dragEnd dragEnter dragExit dragLeave dragOver dragStart drop durationChange emptied encrypted ended error gotPointerCapture input invalid keyDown keyPress keyUp load loadedData loadedMetadata loadStart lostPointerCapture mouseDown mouseMove mouseOut mouseOver mouseUp paste pause play playing pointerCancel pointerDown pointerMove pointerOut pointerOver pointerUp progress rateChange reset resize seeked seeking stalled submit suspend timeUpdate touchCancel touchEnd touchStart volumeChange scroll toggle touchMove waiting wheel".split(" ");
function Rt(e, t) {
  qa.set(e, t), bt(t, [e]);
}
for (var fi = 0; fi < us.length; fi++) {
  var di = us[fi], Zd = di.toLowerCase(), Jd = di[0].toUpperCase() + di.slice(1);
  Rt(Zd, "on" + Jd);
}
Rt(Ga, "onAnimationEnd");
Rt(Xa, "onAnimationIteration");
Rt(Za, "onAnimationStart");
Rt("dblclick", "onDoubleClick");
Rt("focusin", "onFocus");
Rt("focusout", "onBlur");
Rt(Ja, "onTransitionEnd");
Cn("onMouseEnter", ["mouseout", "mouseover"]);
Cn("onMouseLeave", ["mouseout", "mouseover"]);
Cn("onPointerEnter", ["pointerout", "pointerover"]);
Cn("onPointerLeave", ["pointerout", "pointerover"]);
bt("onChange", "change click focusin focusout input keydown keyup selectionchange".split(" "));
bt("onSelect", "focusout contextmenu dragend focusin keydown keyup mousedown mouseup selectionchange".split(" "));
bt("onBeforeInput", ["compositionend", "keypress", "textInput", "paste"]);
bt("onCompositionEnd", "compositionend focusout keydown keypress keyup mousedown".split(" "));
bt("onCompositionStart", "compositionstart focusout keydown keypress keyup mousedown".split(" "));
bt("onCompositionUpdate", "compositionupdate focusout keydown keypress keyup mousedown".split(" "));
var Jn = "abort canplay canplaythrough durationchange emptied encrypted ended error loadeddata loadedmetadata loadstart pause play playing progress ratechange resize seeked seeking stalled suspend timeupdate volumechange waiting".split(" "), qd = new Set("cancel close invalid load scroll toggle".split(" ").concat(Jn));
function os(e, t, n) {
  var r = e.type || "unknown-event";
  e.currentTarget = n, Zf(r, t, void 0, e), e.currentTarget = null;
}
function ba(e, t) {
  t = (t & 4) !== 0;
  for (var n = 0; n < e.length; n++) {
    var r = e[n], l = r.event;
    r = r.listeners;
    e: {
      var i = void 0;
      if (t) for (var u = r.length - 1; 0 <= u; u--) {
        var o = r[u], s = o.instance, c = o.currentTarget;
        if (o = o.listener, s !== i && l.isPropagationStopped()) break e;
        os(l, o, c), i = s;
      }
      else for (u = 0; u < r.length; u++) {
        if (o = r[u], s = o.instance, c = o.currentTarget, o = o.listener, s !== i && l.isPropagationStopped()) break e;
        os(l, o, c), i = s;
      }
    }
  }
  if (sl) throw e = Qi, sl = !1, Qi = null, e;
}
function Q(e, t) {
  var n = t[eu];
  n === void 0 && (n = t[eu] = /* @__PURE__ */ new Set());
  var r = e + "__bubble";
  n.has(r) || (ec(t, e, 2, !1), n.add(r));
}
function pi(e, t, n) {
  var r = 0;
  t && (r |= 4), ec(n, e, r, t);
}
var $r = "_reactListening" + Math.random().toString(36).slice(2);
function hr(e) {
  if (!e[$r]) {
    e[$r] = !0, oa.forEach(function(n) {
      n !== "selectionchange" && (qd.has(n) || pi(n, !1, e), pi(n, !0, e));
    });
    var t = e.nodeType === 9 ? e : e.ownerDocument;
    t === null || t[$r] || (t[$r] = !0, pi("selectionchange", !1, t));
  }
}
function ec(e, t, n, r) {
  switch (Fa(t)) {
    case 1:
      var l = dd;
      break;
    case 4:
      l = pd;
      break;
    default:
      l = Fu;
  }
  n = l.bind(null, t, n, e), l = void 0, !Wi || t !== "touchstart" && t !== "touchmove" && t !== "wheel" || (l = !0), r ? l !== void 0 ? e.addEventListener(t, n, { capture: !0, passive: l }) : e.addEventListener(t, n, !0) : l !== void 0 ? e.addEventListener(t, n, { passive: l }) : e.addEventListener(t, n, !1);
}
function mi(e, t, n, r, l) {
  var i = r;
  if (!(t & 1) && !(t & 2) && r !== null) e: for (; ; ) {
    if (r === null) return;
    var u = r.tag;
    if (u === 3 || u === 4) {
      var o = r.stateNode.containerInfo;
      if (o === l || o.nodeType === 8 && o.parentNode === l) break;
      if (u === 4) for (u = r.return; u !== null; ) {
        var s = u.tag;
        if ((s === 3 || s === 4) && (s = u.stateNode.containerInfo, s === l || s.nodeType === 8 && s.parentNode === l)) return;
        u = u.return;
      }
      for (; o !== null; ) {
        if (u = Wt(o), u === null) return;
        if (s = u.tag, s === 5 || s === 6) {
          r = i = u;
          continue e;
        }
        o = o.parentNode;
      }
    }
    r = r.return;
  }
  Ea(function() {
    var c = i, v = Du(n), h = [];
    e: {
      var m = qa.get(e);
      if (m !== void 0) {
        var S = $u, _ = e;
        switch (e) {
          case "keypress":
            if (Jr(n) === 0) break e;
          case "keydown":
          case "keyup":
            S = Pd;
            break;
          case "focusin":
            _ = "focus", S = oi;
            break;
          case "focusout":
            _ = "blur", S = oi;
            break;
          case "beforeblur":
          case "afterblur":
            S = oi;
            break;
          case "click":
            if (n.button === 2) break e;
          case "auxclick":
          case "dblclick":
          case "mousedown":
          case "mousemove":
          case "mouseup":
          case "mouseout":
          case "mouseover":
          case "contextmenu":
            S = Xo;
            break;
          case "drag":
          case "dragend":
          case "dragenter":
          case "dragexit":
          case "dragleave":
          case "dragover":
          case "dragstart":
          case "drop":
            S = vd;
            break;
          case "touchcancel":
          case "touchend":
          case "touchmove":
          case "touchstart":
            S = Td;
            break;
          case Ga:
          case Xa:
          case Za:
            S = wd;
            break;
          case Ja:
            S = Dd;
            break;
          case "scroll":
            S = md;
            break;
          case "wheel":
            S = Rd;
            break;
          case "copy":
          case "cut":
          case "paste":
            S = kd;
            break;
          case "gotpointercapture":
          case "lostpointercapture":
          case "pointercancel":
          case "pointerdown":
          case "pointermove":
          case "pointerout":
          case "pointerover":
          case "pointerup":
            S = Jo;
        }
        var x = (t & 4) !== 0, O = !x && e === "scroll", f = x ? m !== null ? m + "Capture" : null : m;
        x = [];
        for (var a = c, d; a !== null; ) {
          d = a;
          var g = d.stateNode;
          if (d.tag === 5 && g !== null && (d = g, f !== null && (g = ar(a, f), g != null && x.push(vr(a, g, d)))), O) break;
          a = a.return;
        }
        0 < x.length && (m = new S(m, _, null, n, v), h.push({ event: m, listeners: x }));
      }
    }
    if (!(t & 7)) {
      e: {
        if (m = e === "mouseover" || e === "pointerover", S = e === "mouseout" || e === "pointerout", m && n !== Bi && (_ = n.relatedTarget || n.fromElement) && (Wt(_) || _[pt])) break e;
        if ((S || m) && (m = v.window === v ? v : (m = v.ownerDocument) ? m.defaultView || m.parentWindow : window, S ? (_ = n.relatedTarget || n.toElement, S = c, _ = _ ? Wt(_) : null, _ !== null && (O = en(_), _ !== O || _.tag !== 5 && _.tag !== 6) && (_ = null)) : (S = null, _ = c), S !== _)) {
          if (x = Xo, g = "onMouseLeave", f = "onMouseEnter", a = "mouse", (e === "pointerout" || e === "pointerover") && (x = Jo, g = "onPointerLeave", f = "onPointerEnter", a = "pointer"), O = S == null ? m : dn(S), d = _ == null ? m : dn(_), m = new x(g, a + "leave", S, n, v), m.target = O, m.relatedTarget = d, g = null, Wt(v) === c && (x = new x(f, a + "enter", _, n, v), x.target = d, x.relatedTarget = O, g = x), O = g, S && _) t: {
            for (x = S, f = _, a = 0, d = x; d; d = ln(d)) a++;
            for (d = 0, g = f; g; g = ln(g)) d++;
            for (; 0 < a - d; ) x = ln(x), a--;
            for (; 0 < d - a; ) f = ln(f), d--;
            for (; a--; ) {
              if (x === f || f !== null && x === f.alternate) break t;
              x = ln(x), f = ln(f);
            }
            x = null;
          }
          else x = null;
          S !== null && ss(h, m, S, x, !1), _ !== null && O !== null && ss(h, O, _, x, !0);
        }
      }
      e: {
        if (m = c ? dn(c) : window, S = m.nodeName && m.nodeName.toLowerCase(), S === "select" || S === "input" && m.type === "file") var C = Hd;
        else if (es(m)) if (Wa) C = Kd;
        else {
          C = Qd;
          var j = Wd;
        }
        else (S = m.nodeName) && S.toLowerCase() === "input" && (m.type === "checkbox" || m.type === "radio") && (C = Vd);
        if (C && (C = C(e, c))) {
          Ha(h, C, n, v);
          break e;
        }
        j && j(e, m, c), e === "focusout" && (j = m._wrapperState) && j.controlled && m.type === "number" && Mi(m, "number", m.value);
      }
      switch (j = c ? dn(c) : window, e) {
        case "focusin":
          (es(j) || j.contentEditable === "true") && (cn = j, Gi = c, nr = null);
          break;
        case "focusout":
          nr = Gi = cn = null;
          break;
        case "mousedown":
          Xi = !0;
          break;
        case "contextmenu":
        case "mouseup":
        case "dragend":
          Xi = !1, is(h, n, v);
          break;
        case "selectionchange":
          if (Xd) break;
        case "keydown":
        case "keyup":
          is(h, n, v);
      }
      var P;
      if (Bu) e: {
        switch (e) {
          case "compositionstart":
            var z = "onCompositionStart";
            break e;
          case "compositionend":
            z = "onCompositionEnd";
            break e;
          case "compositionupdate":
            z = "onCompositionUpdate";
            break e;
        }
        z = void 0;
      }
      else an ? Aa(e, n) && (z = "onCompositionEnd") : e === "keydown" && n.keyCode === 229 && (z = "onCompositionStart");
      z && ($a && n.locale !== "ko" && (an || z !== "onCompositionStart" ? z === "onCompositionEnd" && an && (P = Ua()) : (Et = v, Uu = "value" in Et ? Et.value : Et.textContent, an = !0)), j = pl(c, z), 0 < j.length && (z = new Zo(z, e, null, n, v), h.push({ event: z, listeners: j }), P ? z.data = P : (P = Ba(n), P !== null && (z.data = P)))), (P = Fd ? Ud(e, n) : $d(e, n)) && (c = pl(c, "onBeforeInput"), 0 < c.length && (v = new Zo("onBeforeInput", "beforeinput", null, n, v), h.push({ event: v, listeners: c }), v.data = P));
    }
    ba(h, t);
  });
}
function vr(e, t, n) {
  return { instance: e, listener: t, currentTarget: n };
}
function pl(e, t) {
  for (var n = t + "Capture", r = []; e !== null; ) {
    var l = e, i = l.stateNode;
    l.tag === 5 && i !== null && (l = i, i = ar(e, n), i != null && r.unshift(vr(e, i, l)), i = ar(e, t), i != null && r.push(vr(e, i, l))), e = e.return;
  }
  return r;
}
function ln(e) {
  if (e === null) return null;
  do
    e = e.return;
  while (e && e.tag !== 5);
  return e || null;
}
function ss(e, t, n, r, l) {
  for (var i = t._reactName, u = []; n !== null && n !== r; ) {
    var o = n, s = o.alternate, c = o.stateNode;
    if (s !== null && s === r) break;
    o.tag === 5 && c !== null && (o = c, l ? (s = ar(n, i), s != null && u.unshift(vr(n, s, o))) : l || (s = ar(n, i), s != null && u.push(vr(n, s, o)))), n = n.return;
  }
  u.length !== 0 && e.push({ event: t, listeners: u });
}
var bd = /\r\n?/g, ep = /\u0000|\uFFFD/g;
function as(e) {
  return (typeof e == "string" ? e : "" + e).replace(bd, `
`).replace(ep, "");
}
function Ar(e, t, n) {
  if (t = as(t), as(e) !== t && n) throw Error(w(425));
}
function ml() {
}
var Zi = null, Ji = null;
function qi(e, t) {
  return e === "textarea" || e === "noscript" || typeof t.children == "string" || typeof t.children == "number" || typeof t.dangerouslySetInnerHTML == "object" && t.dangerouslySetInnerHTML !== null && t.dangerouslySetInnerHTML.__html != null;
}
var bi = typeof setTimeout == "function" ? setTimeout : void 0, tp = typeof clearTimeout == "function" ? clearTimeout : void 0, cs = typeof Promise == "function" ? Promise : void 0, np = typeof queueMicrotask == "function" ? queueMicrotask : typeof cs < "u" ? function(e) {
  return cs.resolve(null).then(e).catch(rp);
} : bi;
function rp(e) {
  setTimeout(function() {
    throw e;
  });
}
function hi(e, t) {
  var n = t, r = 0;
  do {
    var l = n.nextSibling;
    if (e.removeChild(n), l && l.nodeType === 8) if (n = l.data, n === "/$") {
      if (r === 0) {
        e.removeChild(l), dr(t);
        return;
      }
      r--;
    } else n !== "$" && n !== "$?" && n !== "$!" || r++;
    n = l;
  } while (n);
  dr(t);
}
function Pt(e) {
  for (; e != null; e = e.nextSibling) {
    var t = e.nodeType;
    if (t === 1 || t === 3) break;
    if (t === 8) {
      if (t = e.data, t === "$" || t === "$!" || t === "$?") break;
      if (t === "/$") return null;
    }
  }
  return e;
}
function fs(e) {
  e = e.previousSibling;
  for (var t = 0; e; ) {
    if (e.nodeType === 8) {
      var n = e.data;
      if (n === "$" || n === "$!" || n === "$?") {
        if (t === 0) return e;
        t--;
      } else n === "/$" && t++;
    }
    e = e.previousSibling;
  }
  return null;
}
var In = Math.random().toString(36).slice(2), et = "__reactFiber$" + In, yr = "__reactProps$" + In, pt = "__reactContainer$" + In, eu = "__reactEvents$" + In, lp = "__reactListeners$" + In, ip = "__reactHandles$" + In;
function Wt(e) {
  var t = e[et];
  if (t) return t;
  for (var n = e.parentNode; n; ) {
    if (t = n[pt] || n[et]) {
      if (n = t.alternate, t.child !== null || n !== null && n.child !== null) for (e = fs(e); e !== null; ) {
        if (n = e[et]) return n;
        e = fs(e);
      }
      return t;
    }
    e = n, n = e.parentNode;
  }
  return null;
}
function jr(e) {
  return e = e[et] || e[pt], !e || e.tag !== 5 && e.tag !== 6 && e.tag !== 13 && e.tag !== 3 ? null : e;
}
function dn(e) {
  if (e.tag === 5 || e.tag === 6) return e.stateNode;
  throw Error(w(33));
}
function Rl(e) {
  return e[yr] || null;
}
var tu = [], pn = -1;
function Mt(e) {
  return { current: e };
}
function V(e) {
  0 > pn || (e.current = tu[pn], tu[pn] = null, pn--);
}
function H(e, t) {
  pn++, tu[pn] = e.current, e.current = t;
}
var It = {}, he = Mt(It), _e = Mt(!1), Gt = It;
function Nn(e, t) {
  var n = e.type.contextTypes;
  if (!n) return It;
  var r = e.stateNode;
  if (r && r.__reactInternalMemoizedUnmaskedChildContext === t) return r.__reactInternalMemoizedMaskedChildContext;
  var l = {}, i;
  for (i in n) l[i] = t[i];
  return r && (e = e.stateNode, e.__reactInternalMemoizedUnmaskedChildContext = t, e.__reactInternalMemoizedMaskedChildContext = l), l;
}
function Ee(e) {
  return e = e.childContextTypes, e != null;
}
function hl() {
  V(_e), V(he);
}
function ds(e, t, n) {
  if (he.current !== It) throw Error(w(168));
  H(he, t), H(_e, n);
}
function tc(e, t, n) {
  var r = e.stateNode;
  if (t = t.childContextTypes, typeof r.getChildContext != "function") return n;
  r = r.getChildContext();
  for (var l in r) if (!(l in t)) throw Error(w(108, Wf(e) || "Unknown", l));
  return X({}, n, r);
}
function vl(e) {
  return e = (e = e.stateNode) && e.__reactInternalMemoizedMergedChildContext || It, Gt = he.current, H(he, e), H(_e, _e.current), !0;
}
function ps(e, t, n) {
  var r = e.stateNode;
  if (!r) throw Error(w(169));
  n ? (e = tc(e, t, Gt), r.__reactInternalMemoizedMergedChildContext = e, V(_e), V(he), H(he, e)) : V(_e), H(_e, n);
}
var st = null, Ml = !1, vi = !1;
function nc(e) {
  st === null ? st = [e] : st.push(e);
}
function up(e) {
  Ml = !0, nc(e);
}
function Ft() {
  if (!vi && st !== null) {
    vi = !0;
    var e = 0, t = $;
    try {
      var n = st;
      for ($ = 1; e < n.length; e++) {
        var r = n[e];
        do
          r = r(!0);
        while (r !== null);
      }
      st = null, Ml = !1;
    } catch (l) {
      throw st !== null && (st = st.slice(e + 1)), ja(Iu, Ft), l;
    } finally {
      $ = t, vi = !1;
    }
  }
  return null;
}
var mn = [], hn = 0, yl = null, gl = 0, Re = [], Me = 0, Xt = null, at = 1, ct = "";
function Bt(e, t) {
  mn[hn++] = gl, mn[hn++] = yl, yl = e, gl = t;
}
function rc(e, t, n) {
  Re[Me++] = at, Re[Me++] = ct, Re[Me++] = Xt, Xt = e;
  var r = at;
  e = ct;
  var l = 32 - Ge(r) - 1;
  r &= ~(1 << l), n += 1;
  var i = 32 - Ge(t) + l;
  if (30 < i) {
    var u = l - l % 5;
    i = (r & (1 << u) - 1).toString(32), r >>= u, l -= u, at = 1 << 32 - Ge(t) + l | n << l | r, ct = i + e;
  } else at = 1 << i | n << l | r, ct = e;
}
function Wu(e) {
  e.return !== null && (Bt(e, 1), rc(e, 1, 0));
}
function Qu(e) {
  for (; e === yl; ) yl = mn[--hn], mn[hn] = null, gl = mn[--hn], mn[hn] = null;
  for (; e === Xt; ) Xt = Re[--Me], Re[Me] = null, ct = Re[--Me], Re[Me] = null, at = Re[--Me], Re[Me] = null;
}
var ze = null, Pe = null, K = !1, Ye = null;
function lc(e, t) {
  var n = Fe(5, null, null, 0);
  n.elementType = "DELETED", n.stateNode = t, n.return = e, t = e.deletions, t === null ? (e.deletions = [n], e.flags |= 16) : t.push(n);
}
function ms(e, t) {
  switch (e.tag) {
    case 5:
      var n = e.type;
      return t = t.nodeType !== 1 || n.toLowerCase() !== t.nodeName.toLowerCase() ? null : t, t !== null ? (e.stateNode = t, ze = e, Pe = Pt(t.firstChild), !0) : !1;
    case 6:
      return t = e.pendingProps === "" || t.nodeType !== 3 ? null : t, t !== null ? (e.stateNode = t, ze = e, Pe = null, !0) : !1;
    case 13:
      return t = t.nodeType !== 8 ? null : t, t !== null ? (n = Xt !== null ? { id: at, overflow: ct } : null, e.memoizedState = { dehydrated: t, treeContext: n, retryLane: 1073741824 }, n = Fe(18, null, null, 0), n.stateNode = t, n.return = e, e.child = n, ze = e, Pe = null, !0) : !1;
    default:
      return !1;
  }
}
function nu(e) {
  return (e.mode & 1) !== 0 && (e.flags & 128) === 0;
}
function ru(e) {
  if (K) {
    var t = Pe;
    if (t) {
      var n = t;
      if (!ms(e, t)) {
        if (nu(e)) throw Error(w(418));
        t = Pt(n.nextSibling);
        var r = ze;
        t && ms(e, t) ? lc(r, n) : (e.flags = e.flags & -4097 | 2, K = !1, ze = e);
      }
    } else {
      if (nu(e)) throw Error(w(418));
      e.flags = e.flags & -4097 | 2, K = !1, ze = e;
    }
  }
}
function hs(e) {
  for (e = e.return; e !== null && e.tag !== 5 && e.tag !== 3 && e.tag !== 13; ) e = e.return;
  ze = e;
}
function Br(e) {
  if (e !== ze) return !1;
  if (!K) return hs(e), K = !0, !1;
  var t;
  if ((t = e.tag !== 3) && !(t = e.tag !== 5) && (t = e.type, t = t !== "head" && t !== "body" && !qi(e.type, e.memoizedProps)), t && (t = Pe)) {
    if (nu(e)) throw ic(), Error(w(418));
    for (; t; ) lc(e, t), t = Pt(t.nextSibling);
  }
  if (hs(e), e.tag === 13) {
    if (e = e.memoizedState, e = e !== null ? e.dehydrated : null, !e) throw Error(w(317));
    e: {
      for (e = e.nextSibling, t = 0; e; ) {
        if (e.nodeType === 8) {
          var n = e.data;
          if (n === "/$") {
            if (t === 0) {
              Pe = Pt(e.nextSibling);
              break e;
            }
            t--;
          } else n !== "$" && n !== "$!" && n !== "$?" || t++;
        }
        e = e.nextSibling;
      }
      Pe = null;
    }
  } else Pe = ze ? Pt(e.stateNode.nextSibling) : null;
  return !0;
}
function ic() {
  for (var e = Pe; e; ) e = Pt(e.nextSibling);
}
function jn() {
  Pe = ze = null, K = !1;
}
function Vu(e) {
  Ye === null ? Ye = [e] : Ye.push(e);
}
var op = vt.ReactCurrentBatchConfig;
function Vn(e, t, n) {
  if (e = n.ref, e !== null && typeof e != "function" && typeof e != "object") {
    if (n._owner) {
      if (n = n._owner, n) {
        if (n.tag !== 1) throw Error(w(309));
        var r = n.stateNode;
      }
      if (!r) throw Error(w(147, e));
      var l = r, i = "" + e;
      return t !== null && t.ref !== null && typeof t.ref == "function" && t.ref._stringRef === i ? t.ref : (t = function(u) {
        var o = l.refs;
        u === null ? delete o[i] : o[i] = u;
      }, t._stringRef = i, t);
    }
    if (typeof e != "string") throw Error(w(284));
    if (!n._owner) throw Error(w(290, e));
  }
  return e;
}
function Hr(e, t) {
  throw e = Object.prototype.toString.call(t), Error(w(31, e === "[object Object]" ? "object with keys {" + Object.keys(t).join(", ") + "}" : e));
}
function vs(e) {
  var t = e._init;
  return t(e._payload);
}
function uc(e) {
  function t(f, a) {
    if (e) {
      var d = f.deletions;
      d === null ? (f.deletions = [a], f.flags |= 16) : d.push(a);
    }
  }
  function n(f, a) {
    if (!e) return null;
    for (; a !== null; ) t(f, a), a = a.sibling;
    return null;
  }
  function r(f, a) {
    for (f = /* @__PURE__ */ new Map(); a !== null; ) a.key !== null ? f.set(a.key, a) : f.set(a.index, a), a = a.sibling;
    return f;
  }
  function l(f, a) {
    return f = Ot(f, a), f.index = 0, f.sibling = null, f;
  }
  function i(f, a, d) {
    return f.index = d, e ? (d = f.alternate, d !== null ? (d = d.index, d < a ? (f.flags |= 2, a) : d) : (f.flags |= 2, a)) : (f.flags |= 1048576, a);
  }
  function u(f) {
    return e && f.alternate === null && (f.flags |= 2), f;
  }
  function o(f, a, d, g) {
    return a === null || a.tag !== 6 ? (a = Ei(d, f.mode, g), a.return = f, a) : (a = l(a, d), a.return = f, a);
  }
  function s(f, a, d, g) {
    var C = d.type;
    return C === sn ? v(f, a, d.props.children, g, d.key) : a !== null && (a.elementType === C || typeof C == "object" && C !== null && C.$$typeof === wt && vs(C) === a.type) ? (g = l(a, d.props), g.ref = Vn(f, a, d), g.return = f, g) : (g = ll(d.type, d.key, d.props, null, f.mode, g), g.ref = Vn(f, a, d), g.return = f, g);
  }
  function c(f, a, d, g) {
    return a === null || a.tag !== 4 || a.stateNode.containerInfo !== d.containerInfo || a.stateNode.implementation !== d.implementation ? (a = xi(d, f.mode, g), a.return = f, a) : (a = l(a, d.children || []), a.return = f, a);
  }
  function v(f, a, d, g, C) {
    return a === null || a.tag !== 7 ? (a = Yt(d, f.mode, g, C), a.return = f, a) : (a = l(a, d), a.return = f, a);
  }
  function h(f, a, d) {
    if (typeof a == "string" && a !== "" || typeof a == "number") return a = Ei("" + a, f.mode, d), a.return = f, a;
    if (typeof a == "object" && a !== null) {
      switch (a.$$typeof) {
        case Tr:
          return d = ll(a.type, a.key, a.props, null, f.mode, d), d.ref = Vn(f, null, a), d.return = f, d;
        case on:
          return a = xi(a, f.mode, d), a.return = f, a;
        case wt:
          var g = a._init;
          return h(f, g(a._payload), d);
      }
      if (Xn(a) || An(a)) return a = Yt(a, f.mode, d, null), a.return = f, a;
      Hr(f, a);
    }
    return null;
  }
  function m(f, a, d, g) {
    var C = a !== null ? a.key : null;
    if (typeof d == "string" && d !== "" || typeof d == "number") return C !== null ? null : o(f, a, "" + d, g);
    if (typeof d == "object" && d !== null) {
      switch (d.$$typeof) {
        case Tr:
          return d.key === C ? s(f, a, d, g) : null;
        case on:
          return d.key === C ? c(f, a, d, g) : null;
        case wt:
          return C = d._init, m(
            f,
            a,
            C(d._payload),
            g
          );
      }
      if (Xn(d) || An(d)) return C !== null ? null : v(f, a, d, g, null);
      Hr(f, d);
    }
    return null;
  }
  function S(f, a, d, g, C) {
    if (typeof g == "string" && g !== "" || typeof g == "number") return f = f.get(d) || null, o(a, f, "" + g, C);
    if (typeof g == "object" && g !== null) {
      switch (g.$$typeof) {
        case Tr:
          return f = f.get(g.key === null ? d : g.key) || null, s(a, f, g, C);
        case on:
          return f = f.get(g.key === null ? d : g.key) || null, c(a, f, g, C);
        case wt:
          var j = g._init;
          return S(f, a, d, j(g._payload), C);
      }
      if (Xn(g) || An(g)) return f = f.get(d) || null, v(a, f, g, C, null);
      Hr(a, g);
    }
    return null;
  }
  function _(f, a, d, g) {
    for (var C = null, j = null, P = a, z = a = 0, Z = null; P !== null && z < d.length; z++) {
      P.index > z ? (Z = P, P = null) : Z = P.sibling;
      var F = m(f, P, d[z], g);
      if (F === null) {
        P === null && (P = Z);
        break;
      }
      e && P && F.alternate === null && t(f, P), a = i(F, a, z), j === null ? C = F : j.sibling = F, j = F, P = Z;
    }
    if (z === d.length) return n(f, P), K && Bt(f, z), C;
    if (P === null) {
      for (; z < d.length; z++) P = h(f, d[z], g), P !== null && (a = i(P, a, z), j === null ? C = P : j.sibling = P, j = P);
      return K && Bt(f, z), C;
    }
    for (P = r(f, P); z < d.length; z++) Z = S(P, f, z, d[z], g), Z !== null && (e && Z.alternate !== null && P.delete(Z.key === null ? z : Z.key), a = i(Z, a, z), j === null ? C = Z : j.sibling = Z, j = Z);
    return e && P.forEach(function(re) {
      return t(f, re);
    }), K && Bt(f, z), C;
  }
  function x(f, a, d, g) {
    var C = An(d);
    if (typeof C != "function") throw Error(w(150));
    if (d = C.call(d), d == null) throw Error(w(151));
    for (var j = C = null, P = a, z = a = 0, Z = null, F = d.next(); P !== null && !F.done; z++, F = d.next()) {
      P.index > z ? (Z = P, P = null) : Z = P.sibling;
      var re = m(f, P, F.value, g);
      if (re === null) {
        P === null && (P = Z);
        break;
      }
      e && P && re.alternate === null && t(f, P), a = i(re, a, z), j === null ? C = re : j.sibling = re, j = re, P = Z;
    }
    if (F.done) return n(
      f,
      P
    ), K && Bt(f, z), C;
    if (P === null) {
      for (; !F.done; z++, F = d.next()) F = h(f, F.value, g), F !== null && (a = i(F, a, z), j === null ? C = F : j.sibling = F, j = F);
      return K && Bt(f, z), C;
    }
    for (P = r(f, P); !F.done; z++, F = d.next()) F = S(P, f, z, F.value, g), F !== null && (e && F.alternate !== null && P.delete(F.key === null ? z : F.key), a = i(F, a, z), j === null ? C = F : j.sibling = F, j = F);
    return e && P.forEach(function(De) {
      return t(f, De);
    }), K && Bt(f, z), C;
  }
  function O(f, a, d, g) {
    if (typeof d == "object" && d !== null && d.type === sn && d.key === null && (d = d.props.children), typeof d == "object" && d !== null) {
      switch (d.$$typeof) {
        case Tr:
          e: {
            for (var C = d.key, j = a; j !== null; ) {
              if (j.key === C) {
                if (C = d.type, C === sn) {
                  if (j.tag === 7) {
                    n(f, j.sibling), a = l(j, d.props.children), a.return = f, f = a;
                    break e;
                  }
                } else if (j.elementType === C || typeof C == "object" && C !== null && C.$$typeof === wt && vs(C) === j.type) {
                  n(f, j.sibling), a = l(j, d.props), a.ref = Vn(f, j, d), a.return = f, f = a;
                  break e;
                }
                n(f, j);
                break;
              } else t(f, j);
              j = j.sibling;
            }
            d.type === sn ? (a = Yt(d.props.children, f.mode, g, d.key), a.return = f, f = a) : (g = ll(d.type, d.key, d.props, null, f.mode, g), g.ref = Vn(f, a, d), g.return = f, f = g);
          }
          return u(f);
        case on:
          e: {
            for (j = d.key; a !== null; ) {
              if (a.key === j) if (a.tag === 4 && a.stateNode.containerInfo === d.containerInfo && a.stateNode.implementation === d.implementation) {
                n(f, a.sibling), a = l(a, d.children || []), a.return = f, f = a;
                break e;
              } else {
                n(f, a);
                break;
              }
              else t(f, a);
              a = a.sibling;
            }
            a = xi(d, f.mode, g), a.return = f, f = a;
          }
          return u(f);
        case wt:
          return j = d._init, O(f, a, j(d._payload), g);
      }
      if (Xn(d)) return _(f, a, d, g);
      if (An(d)) return x(f, a, d, g);
      Hr(f, d);
    }
    return typeof d == "string" && d !== "" || typeof d == "number" ? (d = "" + d, a !== null && a.tag === 6 ? (n(f, a.sibling), a = l(a, d), a.return = f, f = a) : (n(f, a), a = Ei(d, f.mode, g), a.return = f, f = a), u(f)) : n(f, a);
  }
  return O;
}
var Pn = uc(!0), oc = uc(!1), wl = Mt(null), Sl = null, vn = null, Ku = null;
function Yu() {
  Ku = vn = Sl = null;
}
function Gu(e) {
  var t = wl.current;
  V(wl), e._currentValue = t;
}
function lu(e, t, n) {
  for (; e !== null; ) {
    var r = e.alternate;
    if ((e.childLanes & t) !== t ? (e.childLanes |= t, r !== null && (r.childLanes |= t)) : r !== null && (r.childLanes & t) !== t && (r.childLanes |= t), e === n) break;
    e = e.return;
  }
}
function En(e, t) {
  Sl = e, Ku = vn = null, e = e.dependencies, e !== null && e.firstContext !== null && (e.lanes & t && (ke = !0), e.firstContext = null);
}
function $e(e) {
  var t = e._currentValue;
  if (Ku !== e) if (e = { context: e, memoizedValue: t, next: null }, vn === null) {
    if (Sl === null) throw Error(w(308));
    vn = e, Sl.dependencies = { lanes: 0, firstContext: e };
  } else vn = vn.next = e;
  return t;
}
var Qt = null;
function Xu(e) {
  Qt === null ? Qt = [e] : Qt.push(e);
}
function sc(e, t, n, r) {
  var l = t.interleaved;
  return l === null ? (n.next = n, Xu(t)) : (n.next = l.next, l.next = n), t.interleaved = n, mt(e, r);
}
function mt(e, t) {
  e.lanes |= t;
  var n = e.alternate;
  for (n !== null && (n.lanes |= t), n = e, e = e.return; e !== null; ) e.childLanes |= t, n = e.alternate, n !== null && (n.childLanes |= t), n = e, e = e.return;
  return n.tag === 3 ? n.stateNode : null;
}
var St = !1;
function Zu(e) {
  e.updateQueue = { baseState: e.memoizedState, firstBaseUpdate: null, lastBaseUpdate: null, shared: { pending: null, interleaved: null, lanes: 0 }, effects: null };
}
function ac(e, t) {
  e = e.updateQueue, t.updateQueue === e && (t.updateQueue = { baseState: e.baseState, firstBaseUpdate: e.firstBaseUpdate, lastBaseUpdate: e.lastBaseUpdate, shared: e.shared, effects: e.effects });
}
function ft(e, t) {
  return { eventTime: e, lane: t, tag: 0, payload: null, callback: null, next: null };
}
function zt(e, t, n) {
  var r = e.updateQueue;
  if (r === null) return null;
  if (r = r.shared, U & 2) {
    var l = r.pending;
    return l === null ? t.next = t : (t.next = l.next, l.next = t), r.pending = t, mt(e, n);
  }
  return l = r.interleaved, l === null ? (t.next = t, Xu(r)) : (t.next = l.next, l.next = t), r.interleaved = t, mt(e, n);
}
function qr(e, t, n) {
  if (t = t.updateQueue, t !== null && (t = t.shared, (n & 4194240) !== 0)) {
    var r = t.lanes;
    r &= e.pendingLanes, n |= r, t.lanes = n, Ru(e, n);
  }
}
function ys(e, t) {
  var n = e.updateQueue, r = e.alternate;
  if (r !== null && (r = r.updateQueue, n === r)) {
    var l = null, i = null;
    if (n = n.firstBaseUpdate, n !== null) {
      do {
        var u = { eventTime: n.eventTime, lane: n.lane, tag: n.tag, payload: n.payload, callback: n.callback, next: null };
        i === null ? l = i = u : i = i.next = u, n = n.next;
      } while (n !== null);
      i === null ? l = i = t : i = i.next = t;
    } else l = i = t;
    n = { baseState: r.baseState, firstBaseUpdate: l, lastBaseUpdate: i, shared: r.shared, effects: r.effects }, e.updateQueue = n;
    return;
  }
  e = n.lastBaseUpdate, e === null ? n.firstBaseUpdate = t : e.next = t, n.lastBaseUpdate = t;
}
function kl(e, t, n, r) {
  var l = e.updateQueue;
  St = !1;
  var i = l.firstBaseUpdate, u = l.lastBaseUpdate, o = l.shared.pending;
  if (o !== null) {
    l.shared.pending = null;
    var s = o, c = s.next;
    s.next = null, u === null ? i = c : u.next = c, u = s;
    var v = e.alternate;
    v !== null && (v = v.updateQueue, o = v.lastBaseUpdate, o !== u && (o === null ? v.firstBaseUpdate = c : o.next = c, v.lastBaseUpdate = s));
  }
  if (i !== null) {
    var h = l.baseState;
    u = 0, v = c = s = null, o = i;
    do {
      var m = o.lane, S = o.eventTime;
      if ((r & m) === m) {
        v !== null && (v = v.next = {
          eventTime: S,
          lane: 0,
          tag: o.tag,
          payload: o.payload,
          callback: o.callback,
          next: null
        });
        e: {
          var _ = e, x = o;
          switch (m = t, S = n, x.tag) {
            case 1:
              if (_ = x.payload, typeof _ == "function") {
                h = _.call(S, h, m);
                break e;
              }
              h = _;
              break e;
            case 3:
              _.flags = _.flags & -65537 | 128;
            case 0:
              if (_ = x.payload, m = typeof _ == "function" ? _.call(S, h, m) : _, m == null) break e;
              h = X({}, h, m);
              break e;
            case 2:
              St = !0;
          }
        }
        o.callback !== null && o.lane !== 0 && (e.flags |= 64, m = l.effects, m === null ? l.effects = [o] : m.push(o));
      } else S = { eventTime: S, lane: m, tag: o.tag, payload: o.payload, callback: o.callback, next: null }, v === null ? (c = v = S, s = h) : v = v.next = S, u |= m;
      if (o = o.next, o === null) {
        if (o = l.shared.pending, o === null) break;
        m = o, o = m.next, m.next = null, l.lastBaseUpdate = m, l.shared.pending = null;
      }
    } while (!0);
    if (v === null && (s = h), l.baseState = s, l.firstBaseUpdate = c, l.lastBaseUpdate = v, t = l.shared.interleaved, t !== null) {
      l = t;
      do
        u |= l.lane, l = l.next;
      while (l !== t);
    } else i === null && (l.shared.lanes = 0);
    Jt |= u, e.lanes = u, e.memoizedState = h;
  }
}
function gs(e, t, n) {
  if (e = t.effects, t.effects = null, e !== null) for (t = 0; t < e.length; t++) {
    var r = e[t], l = r.callback;
    if (l !== null) {
      if (r.callback = null, r = n, typeof l != "function") throw Error(w(191, l));
      l.call(r);
    }
  }
}
var Pr = {}, nt = Mt(Pr), gr = Mt(Pr), wr = Mt(Pr);
function Vt(e) {
  if (e === Pr) throw Error(w(174));
  return e;
}
function Ju(e, t) {
  switch (H(wr, t), H(gr, e), H(nt, Pr), e = t.nodeType, e) {
    case 9:
    case 11:
      t = (t = t.documentElement) ? t.namespaceURI : Ui(null, "");
      break;
    default:
      e = e === 8 ? t.parentNode : t, t = e.namespaceURI || null, e = e.tagName, t = Ui(t, e);
  }
  V(nt), H(nt, t);
}
function zn() {
  V(nt), V(gr), V(wr);
}
function cc(e) {
  Vt(wr.current);
  var t = Vt(nt.current), n = Ui(t, e.type);
  t !== n && (H(gr, e), H(nt, n));
}
function qu(e) {
  gr.current === e && (V(nt), V(gr));
}
var Y = Mt(0);
function _l(e) {
  for (var t = e; t !== null; ) {
    if (t.tag === 13) {
      var n = t.memoizedState;
      if (n !== null && (n = n.dehydrated, n === null || n.data === "$?" || n.data === "$!")) return t;
    } else if (t.tag === 19 && t.memoizedProps.revealOrder !== void 0) {
      if (t.flags & 128) return t;
    } else if (t.child !== null) {
      t.child.return = t, t = t.child;
      continue;
    }
    if (t === e) break;
    for (; t.sibling === null; ) {
      if (t.return === null || t.return === e) return null;
      t = t.return;
    }
    t.sibling.return = t.return, t = t.sibling;
  }
  return null;
}
var yi = [];
function bu() {
  for (var e = 0; e < yi.length; e++) yi[e]._workInProgressVersionPrimary = null;
  yi.length = 0;
}
var br = vt.ReactCurrentDispatcher, gi = vt.ReactCurrentBatchConfig, Zt = 0, G = null, le = null, ue = null, El = !1, rr = !1, Sr = 0, sp = 0;
function de() {
  throw Error(w(321));
}
function eo(e, t) {
  if (t === null) return !1;
  for (var n = 0; n < t.length && n < e.length; n++) if (!Ze(e[n], t[n])) return !1;
  return !0;
}
function to(e, t, n, r, l, i) {
  if (Zt = i, G = t, t.memoizedState = null, t.updateQueue = null, t.lanes = 0, br.current = e === null || e.memoizedState === null ? dp : pp, e = n(r, l), rr) {
    i = 0;
    do {
      if (rr = !1, Sr = 0, 25 <= i) throw Error(w(301));
      i += 1, ue = le = null, t.updateQueue = null, br.current = mp, e = n(r, l);
    } while (rr);
  }
  if (br.current = xl, t = le !== null && le.next !== null, Zt = 0, ue = le = G = null, El = !1, t) throw Error(w(300));
  return e;
}
function no() {
  var e = Sr !== 0;
  return Sr = 0, e;
}
function be() {
  var e = { memoizedState: null, baseState: null, baseQueue: null, queue: null, next: null };
  return ue === null ? G.memoizedState = ue = e : ue = ue.next = e, ue;
}
function Ae() {
  if (le === null) {
    var e = G.alternate;
    e = e !== null ? e.memoizedState : null;
  } else e = le.next;
  var t = ue === null ? G.memoizedState : ue.next;
  if (t !== null) ue = t, le = e;
  else {
    if (e === null) throw Error(w(310));
    le = e, e = { memoizedState: le.memoizedState, baseState: le.baseState, baseQueue: le.baseQueue, queue: le.queue, next: null }, ue === null ? G.memoizedState = ue = e : ue = ue.next = e;
  }
  return ue;
}
function kr(e, t) {
  return typeof t == "function" ? t(e) : t;
}
function wi(e) {
  var t = Ae(), n = t.queue;
  if (n === null) throw Error(w(311));
  n.lastRenderedReducer = e;
  var r = le, l = r.baseQueue, i = n.pending;
  if (i !== null) {
    if (l !== null) {
      var u = l.next;
      l.next = i.next, i.next = u;
    }
    r.baseQueue = l = i, n.pending = null;
  }
  if (l !== null) {
    i = l.next, r = r.baseState;
    var o = u = null, s = null, c = i;
    do {
      var v = c.lane;
      if ((Zt & v) === v) s !== null && (s = s.next = { lane: 0, action: c.action, hasEagerState: c.hasEagerState, eagerState: c.eagerState, next: null }), r = c.hasEagerState ? c.eagerState : e(r, c.action);
      else {
        var h = {
          lane: v,
          action: c.action,
          hasEagerState: c.hasEagerState,
          eagerState: c.eagerState,
          next: null
        };
        s === null ? (o = s = h, u = r) : s = s.next = h, G.lanes |= v, Jt |= v;
      }
      c = c.next;
    } while (c !== null && c !== i);
    s === null ? u = r : s.next = o, Ze(r, t.memoizedState) || (ke = !0), t.memoizedState = r, t.baseState = u, t.baseQueue = s, n.lastRenderedState = r;
  }
  if (e = n.interleaved, e !== null) {
    l = e;
    do
      i = l.lane, G.lanes |= i, Jt |= i, l = l.next;
    while (l !== e);
  } else l === null && (n.lanes = 0);
  return [t.memoizedState, n.dispatch];
}
function Si(e) {
  var t = Ae(), n = t.queue;
  if (n === null) throw Error(w(311));
  n.lastRenderedReducer = e;
  var r = n.dispatch, l = n.pending, i = t.memoizedState;
  if (l !== null) {
    n.pending = null;
    var u = l = l.next;
    do
      i = e(i, u.action), u = u.next;
    while (u !== l);
    Ze(i, t.memoizedState) || (ke = !0), t.memoizedState = i, t.baseQueue === null && (t.baseState = i), n.lastRenderedState = i;
  }
  return [i, r];
}
function fc() {
}
function dc(e, t) {
  var n = G, r = Ae(), l = t(), i = !Ze(r.memoizedState, l);
  if (i && (r.memoizedState = l, ke = !0), r = r.queue, ro(hc.bind(null, n, r, e), [e]), r.getSnapshot !== t || i || ue !== null && ue.memoizedState.tag & 1) {
    if (n.flags |= 2048, _r(9, mc.bind(null, n, r, l, t), void 0, null), oe === null) throw Error(w(349));
    Zt & 30 || pc(n, t, l);
  }
  return l;
}
function pc(e, t, n) {
  e.flags |= 16384, e = { getSnapshot: t, value: n }, t = G.updateQueue, t === null ? (t = { lastEffect: null, stores: null }, G.updateQueue = t, t.stores = [e]) : (n = t.stores, n === null ? t.stores = [e] : n.push(e));
}
function mc(e, t, n, r) {
  t.value = n, t.getSnapshot = r, vc(t) && yc(e);
}
function hc(e, t, n) {
  return n(function() {
    vc(t) && yc(e);
  });
}
function vc(e) {
  var t = e.getSnapshot;
  e = e.value;
  try {
    var n = t();
    return !Ze(e, n);
  } catch {
    return !0;
  }
}
function yc(e) {
  var t = mt(e, 1);
  t !== null && Xe(t, e, 1, -1);
}
function ws(e) {
  var t = be();
  return typeof e == "function" && (e = e()), t.memoizedState = t.baseState = e, e = { pending: null, interleaved: null, lanes: 0, dispatch: null, lastRenderedReducer: kr, lastRenderedState: e }, t.queue = e, e = e.dispatch = fp.bind(null, G, e), [t.memoizedState, e];
}
function _r(e, t, n, r) {
  return e = { tag: e, create: t, destroy: n, deps: r, next: null }, t = G.updateQueue, t === null ? (t = { lastEffect: null, stores: null }, G.updateQueue = t, t.lastEffect = e.next = e) : (n = t.lastEffect, n === null ? t.lastEffect = e.next = e : (r = n.next, n.next = e, e.next = r, t.lastEffect = e)), e;
}
function gc() {
  return Ae().memoizedState;
}
function el(e, t, n, r) {
  var l = be();
  G.flags |= e, l.memoizedState = _r(1 | t, n, void 0, r === void 0 ? null : r);
}
function Fl(e, t, n, r) {
  var l = Ae();
  r = r === void 0 ? null : r;
  var i = void 0;
  if (le !== null) {
    var u = le.memoizedState;
    if (i = u.destroy, r !== null && eo(r, u.deps)) {
      l.memoizedState = _r(t, n, i, r);
      return;
    }
  }
  G.flags |= e, l.memoizedState = _r(1 | t, n, i, r);
}
function Ss(e, t) {
  return el(8390656, 8, e, t);
}
function ro(e, t) {
  return Fl(2048, 8, e, t);
}
function wc(e, t) {
  return Fl(4, 2, e, t);
}
function Sc(e, t) {
  return Fl(4, 4, e, t);
}
function kc(e, t) {
  if (typeof t == "function") return e = e(), t(e), function() {
    t(null);
  };
  if (t != null) return e = e(), t.current = e, function() {
    t.current = null;
  };
}
function _c(e, t, n) {
  return n = n != null ? n.concat([e]) : null, Fl(4, 4, kc.bind(null, t, e), n);
}
function lo() {
}
function Ec(e, t) {
  var n = Ae();
  t = t === void 0 ? null : t;
  var r = n.memoizedState;
  return r !== null && t !== null && eo(t, r[1]) ? r[0] : (n.memoizedState = [e, t], e);
}
function xc(e, t) {
  var n = Ae();
  t = t === void 0 ? null : t;
  var r = n.memoizedState;
  return r !== null && t !== null && eo(t, r[1]) ? r[0] : (e = e(), n.memoizedState = [e, t], e);
}
function Cc(e, t, n) {
  return Zt & 21 ? (Ze(n, t) || (n = La(), G.lanes |= n, Jt |= n, e.baseState = !0), t) : (e.baseState && (e.baseState = !1, ke = !0), e.memoizedState = n);
}
function ap(e, t) {
  var n = $;
  $ = n !== 0 && 4 > n ? n : 4, e(!0);
  var r = gi.transition;
  gi.transition = {};
  try {
    e(!1), t();
  } finally {
    $ = n, gi.transition = r;
  }
}
function Nc() {
  return Ae().memoizedState;
}
function cp(e, t, n) {
  var r = Tt(e);
  if (n = { lane: r, action: n, hasEagerState: !1, eagerState: null, next: null }, jc(e)) Pc(t, n);
  else if (n = sc(e, t, n, r), n !== null) {
    var l = ye();
    Xe(n, e, r, l), zc(n, t, r);
  }
}
function fp(e, t, n) {
  var r = Tt(e), l = { lane: r, action: n, hasEagerState: !1, eagerState: null, next: null };
  if (jc(e)) Pc(t, l);
  else {
    var i = e.alternate;
    if (e.lanes === 0 && (i === null || i.lanes === 0) && (i = t.lastRenderedReducer, i !== null)) try {
      var u = t.lastRenderedState, o = i(u, n);
      if (l.hasEagerState = !0, l.eagerState = o, Ze(o, u)) {
        var s = t.interleaved;
        s === null ? (l.next = l, Xu(t)) : (l.next = s.next, s.next = l), t.interleaved = l;
        return;
      }
    } catch {
    } finally {
    }
    n = sc(e, t, l, r), n !== null && (l = ye(), Xe(n, e, r, l), zc(n, t, r));
  }
}
function jc(e) {
  var t = e.alternate;
  return e === G || t !== null && t === G;
}
function Pc(e, t) {
  rr = El = !0;
  var n = e.pending;
  n === null ? t.next = t : (t.next = n.next, n.next = t), e.pending = t;
}
function zc(e, t, n) {
  if (n & 4194240) {
    var r = t.lanes;
    r &= e.pendingLanes, n |= r, t.lanes = n, Ru(e, n);
  }
}
var xl = { readContext: $e, useCallback: de, useContext: de, useEffect: de, useImperativeHandle: de, useInsertionEffect: de, useLayoutEffect: de, useMemo: de, useReducer: de, useRef: de, useState: de, useDebugValue: de, useDeferredValue: de, useTransition: de, useMutableSource: de, useSyncExternalStore: de, useId: de, unstable_isNewReconciler: !1 }, dp = { readContext: $e, useCallback: function(e, t) {
  return be().memoizedState = [e, t === void 0 ? null : t], e;
}, useContext: $e, useEffect: Ss, useImperativeHandle: function(e, t, n) {
  return n = n != null ? n.concat([e]) : null, el(
    4194308,
    4,
    kc.bind(null, t, e),
    n
  );
}, useLayoutEffect: function(e, t) {
  return el(4194308, 4, e, t);
}, useInsertionEffect: function(e, t) {
  return el(4, 2, e, t);
}, useMemo: function(e, t) {
  var n = be();
  return t = t === void 0 ? null : t, e = e(), n.memoizedState = [e, t], e;
}, useReducer: function(e, t, n) {
  var r = be();
  return t = n !== void 0 ? n(t) : t, r.memoizedState = r.baseState = t, e = { pending: null, interleaved: null, lanes: 0, dispatch: null, lastRenderedReducer: e, lastRenderedState: t }, r.queue = e, e = e.dispatch = cp.bind(null, G, e), [r.memoizedState, e];
}, useRef: function(e) {
  var t = be();
  return e = { current: e }, t.memoizedState = e;
}, useState: ws, useDebugValue: lo, useDeferredValue: function(e) {
  return be().memoizedState = e;
}, useTransition: function() {
  var e = ws(!1), t = e[0];
  return e = ap.bind(null, e[1]), be().memoizedState = e, [t, e];
}, useMutableSource: function() {
}, useSyncExternalStore: function(e, t, n) {
  var r = G, l = be();
  if (K) {
    if (n === void 0) throw Error(w(407));
    n = n();
  } else {
    if (n = t(), oe === null) throw Error(w(349));
    Zt & 30 || pc(r, t, n);
  }
  l.memoizedState = n;
  var i = { value: n, getSnapshot: t };
  return l.queue = i, Ss(hc.bind(
    null,
    r,
    i,
    e
  ), [e]), r.flags |= 2048, _r(9, mc.bind(null, r, i, n, t), void 0, null), n;
}, useId: function() {
  var e = be(), t = oe.identifierPrefix;
  if (K) {
    var n = ct, r = at;
    n = (r & ~(1 << 32 - Ge(r) - 1)).toString(32) + n, t = ":" + t + "R" + n, n = Sr++, 0 < n && (t += "H" + n.toString(32)), t += ":";
  } else n = sp++, t = ":" + t + "r" + n.toString(32) + ":";
  return e.memoizedState = t;
}, unstable_isNewReconciler: !1 }, pp = {
  readContext: $e,
  useCallback: Ec,
  useContext: $e,
  useEffect: ro,
  useImperativeHandle: _c,
  useInsertionEffect: wc,
  useLayoutEffect: Sc,
  useMemo: xc,
  useReducer: wi,
  useRef: gc,
  useState: function() {
    return wi(kr);
  },
  useDebugValue: lo,
  useDeferredValue: function(e) {
    var t = Ae();
    return Cc(t, le.memoizedState, e);
  },
  useTransition: function() {
    var e = wi(kr)[0], t = Ae().memoizedState;
    return [e, t];
  },
  useMutableSource: fc,
  useSyncExternalStore: dc,
  useId: Nc,
  unstable_isNewReconciler: !1
}, mp = { readContext: $e, useCallback: Ec, useContext: $e, useEffect: ro, useImperativeHandle: _c, useInsertionEffect: wc, useLayoutEffect: Sc, useMemo: xc, useReducer: Si, useRef: gc, useState: function() {
  return Si(kr);
}, useDebugValue: lo, useDeferredValue: function(e) {
  var t = Ae();
  return le === null ? t.memoizedState = e : Cc(t, le.memoizedState, e);
}, useTransition: function() {
  var e = Si(kr)[0], t = Ae().memoizedState;
  return [e, t];
}, useMutableSource: fc, useSyncExternalStore: dc, useId: Nc, unstable_isNewReconciler: !1 };
function Ve(e, t) {
  if (e && e.defaultProps) {
    t = X({}, t), e = e.defaultProps;
    for (var n in e) t[n] === void 0 && (t[n] = e[n]);
    return t;
  }
  return t;
}
function iu(e, t, n, r) {
  t = e.memoizedState, n = n(r, t), n = n == null ? t : X({}, t, n), e.memoizedState = n, e.lanes === 0 && (e.updateQueue.baseState = n);
}
var Ul = { isMounted: function(e) {
  return (e = e._reactInternals) ? en(e) === e : !1;
}, enqueueSetState: function(e, t, n) {
  e = e._reactInternals;
  var r = ye(), l = Tt(e), i = ft(r, l);
  i.payload = t, n != null && (i.callback = n), t = zt(e, i, l), t !== null && (Xe(t, e, l, r), qr(t, e, l));
}, enqueueReplaceState: function(e, t, n) {
  e = e._reactInternals;
  var r = ye(), l = Tt(e), i = ft(r, l);
  i.tag = 1, i.payload = t, n != null && (i.callback = n), t = zt(e, i, l), t !== null && (Xe(t, e, l, r), qr(t, e, l));
}, enqueueForceUpdate: function(e, t) {
  e = e._reactInternals;
  var n = ye(), r = Tt(e), l = ft(n, r);
  l.tag = 2, t != null && (l.callback = t), t = zt(e, l, r), t !== null && (Xe(t, e, r, n), qr(t, e, r));
} };
function ks(e, t, n, r, l, i, u) {
  return e = e.stateNode, typeof e.shouldComponentUpdate == "function" ? e.shouldComponentUpdate(r, i, u) : t.prototype && t.prototype.isPureReactComponent ? !mr(n, r) || !mr(l, i) : !0;
}
function Lc(e, t, n) {
  var r = !1, l = It, i = t.contextType;
  return typeof i == "object" && i !== null ? i = $e(i) : (l = Ee(t) ? Gt : he.current, r = t.contextTypes, i = (r = r != null) ? Nn(e, l) : It), t = new t(n, i), e.memoizedState = t.state !== null && t.state !== void 0 ? t.state : null, t.updater = Ul, e.stateNode = t, t._reactInternals = e, r && (e = e.stateNode, e.__reactInternalMemoizedUnmaskedChildContext = l, e.__reactInternalMemoizedMaskedChildContext = i), t;
}
function _s(e, t, n, r) {
  e = t.state, typeof t.componentWillReceiveProps == "function" && t.componentWillReceiveProps(n, r), typeof t.UNSAFE_componentWillReceiveProps == "function" && t.UNSAFE_componentWillReceiveProps(n, r), t.state !== e && Ul.enqueueReplaceState(t, t.state, null);
}
function uu(e, t, n, r) {
  var l = e.stateNode;
  l.props = n, l.state = e.memoizedState, l.refs = {}, Zu(e);
  var i = t.contextType;
  typeof i == "object" && i !== null ? l.context = $e(i) : (i = Ee(t) ? Gt : he.current, l.context = Nn(e, i)), l.state = e.memoizedState, i = t.getDerivedStateFromProps, typeof i == "function" && (iu(e, t, i, n), l.state = e.memoizedState), typeof t.getDerivedStateFromProps == "function" || typeof l.getSnapshotBeforeUpdate == "function" || typeof l.UNSAFE_componentWillMount != "function" && typeof l.componentWillMount != "function" || (t = l.state, typeof l.componentWillMount == "function" && l.componentWillMount(), typeof l.UNSAFE_componentWillMount == "function" && l.UNSAFE_componentWillMount(), t !== l.state && Ul.enqueueReplaceState(l, l.state, null), kl(e, n, l, r), l.state = e.memoizedState), typeof l.componentDidMount == "function" && (e.flags |= 4194308);
}
function Ln(e, t) {
  try {
    var n = "", r = t;
    do
      n += Hf(r), r = r.return;
    while (r);
    var l = n;
  } catch (i) {
    l = `
Error generating stack: ` + i.message + `
` + i.stack;
  }
  return { value: e, source: t, stack: l, digest: null };
}
function ki(e, t, n) {
  return { value: e, source: null, stack: n ?? null, digest: t ?? null };
}
function ou(e, t) {
  try {
    console.error(t.value);
  } catch (n) {
    setTimeout(function() {
      throw n;
    });
  }
}
var hp = typeof WeakMap == "function" ? WeakMap : Map;
function Tc(e, t, n) {
  n = ft(-1, n), n.tag = 3, n.payload = { element: null };
  var r = t.value;
  return n.callback = function() {
    Nl || (Nl = !0, yu = r), ou(e, t);
  }, n;
}
function Oc(e, t, n) {
  n = ft(-1, n), n.tag = 3;
  var r = e.type.getDerivedStateFromError;
  if (typeof r == "function") {
    var l = t.value;
    n.payload = function() {
      return r(l);
    }, n.callback = function() {
      ou(e, t);
    };
  }
  var i = e.stateNode;
  return i !== null && typeof i.componentDidCatch == "function" && (n.callback = function() {
    ou(e, t), typeof r != "function" && (Lt === null ? Lt = /* @__PURE__ */ new Set([this]) : Lt.add(this));
    var u = t.stack;
    this.componentDidCatch(t.value, { componentStack: u !== null ? u : "" });
  }), n;
}
function Es(e, t, n) {
  var r = e.pingCache;
  if (r === null) {
    r = e.pingCache = new hp();
    var l = /* @__PURE__ */ new Set();
    r.set(t, l);
  } else l = r.get(t), l === void 0 && (l = /* @__PURE__ */ new Set(), r.set(t, l));
  l.has(n) || (l.add(n), e = zp.bind(null, e, t, n), t.then(e, e));
}
function xs(e) {
  do {
    var t;
    if ((t = e.tag === 13) && (t = e.memoizedState, t = t !== null ? t.dehydrated !== null : !0), t) return e;
    e = e.return;
  } while (e !== null);
  return null;
}
function Cs(e, t, n, r, l) {
  return e.mode & 1 ? (e.flags |= 65536, e.lanes = l, e) : (e === t ? e.flags |= 65536 : (e.flags |= 128, n.flags |= 131072, n.flags &= -52805, n.tag === 1 && (n.alternate === null ? n.tag = 17 : (t = ft(-1, 1), t.tag = 2, zt(n, t, 1))), n.lanes |= 1), e);
}
var vp = vt.ReactCurrentOwner, ke = !1;
function ve(e, t, n, r) {
  t.child = e === null ? oc(t, null, n, r) : Pn(t, e.child, n, r);
}
function Ns(e, t, n, r, l) {
  n = n.render;
  var i = t.ref;
  return En(t, l), r = to(e, t, n, r, i, l), n = no(), e !== null && !ke ? (t.updateQueue = e.updateQueue, t.flags &= -2053, e.lanes &= ~l, ht(e, t, l)) : (K && n && Wu(t), t.flags |= 1, ve(e, t, r, l), t.child);
}
function js(e, t, n, r, l) {
  if (e === null) {
    var i = n.type;
    return typeof i == "function" && !po(i) && i.defaultProps === void 0 && n.compare === null && n.defaultProps === void 0 ? (t.tag = 15, t.type = i, Dc(e, t, i, r, l)) : (e = ll(n.type, null, r, t, t.mode, l), e.ref = t.ref, e.return = t, t.child = e);
  }
  if (i = e.child, !(e.lanes & l)) {
    var u = i.memoizedProps;
    if (n = n.compare, n = n !== null ? n : mr, n(u, r) && e.ref === t.ref) return ht(e, t, l);
  }
  return t.flags |= 1, e = Ot(i, r), e.ref = t.ref, e.return = t, t.child = e;
}
function Dc(e, t, n, r, l) {
  if (e !== null) {
    var i = e.memoizedProps;
    if (mr(i, r) && e.ref === t.ref) if (ke = !1, t.pendingProps = r = i, (e.lanes & l) !== 0) e.flags & 131072 && (ke = !0);
    else return t.lanes = e.lanes, ht(e, t, l);
  }
  return su(e, t, n, r, l);
}
function Ic(e, t, n) {
  var r = t.pendingProps, l = r.children, i = e !== null ? e.memoizedState : null;
  if (r.mode === "hidden") if (!(t.mode & 1)) t.memoizedState = { baseLanes: 0, cachePool: null, transitions: null }, H(gn, je), je |= n;
  else {
    if (!(n & 1073741824)) return e = i !== null ? i.baseLanes | n : n, t.lanes = t.childLanes = 1073741824, t.memoizedState = { baseLanes: e, cachePool: null, transitions: null }, t.updateQueue = null, H(gn, je), je |= e, null;
    t.memoizedState = { baseLanes: 0, cachePool: null, transitions: null }, r = i !== null ? i.baseLanes : n, H(gn, je), je |= r;
  }
  else i !== null ? (r = i.baseLanes | n, t.memoizedState = null) : r = n, H(gn, je), je |= r;
  return ve(e, t, l, n), t.child;
}
function Rc(e, t) {
  var n = t.ref;
  (e === null && n !== null || e !== null && e.ref !== n) && (t.flags |= 512, t.flags |= 2097152);
}
function su(e, t, n, r, l) {
  var i = Ee(n) ? Gt : he.current;
  return i = Nn(t, i), En(t, l), n = to(e, t, n, r, i, l), r = no(), e !== null && !ke ? (t.updateQueue = e.updateQueue, t.flags &= -2053, e.lanes &= ~l, ht(e, t, l)) : (K && r && Wu(t), t.flags |= 1, ve(e, t, n, l), t.child);
}
function Ps(e, t, n, r, l) {
  if (Ee(n)) {
    var i = !0;
    vl(t);
  } else i = !1;
  if (En(t, l), t.stateNode === null) tl(e, t), Lc(t, n, r), uu(t, n, r, l), r = !0;
  else if (e === null) {
    var u = t.stateNode, o = t.memoizedProps;
    u.props = o;
    var s = u.context, c = n.contextType;
    typeof c == "object" && c !== null ? c = $e(c) : (c = Ee(n) ? Gt : he.current, c = Nn(t, c));
    var v = n.getDerivedStateFromProps, h = typeof v == "function" || typeof u.getSnapshotBeforeUpdate == "function";
    h || typeof u.UNSAFE_componentWillReceiveProps != "function" && typeof u.componentWillReceiveProps != "function" || (o !== r || s !== c) && _s(t, u, r, c), St = !1;
    var m = t.memoizedState;
    u.state = m, kl(t, r, u, l), s = t.memoizedState, o !== r || m !== s || _e.current || St ? (typeof v == "function" && (iu(t, n, v, r), s = t.memoizedState), (o = St || ks(t, n, o, r, m, s, c)) ? (h || typeof u.UNSAFE_componentWillMount != "function" && typeof u.componentWillMount != "function" || (typeof u.componentWillMount == "function" && u.componentWillMount(), typeof u.UNSAFE_componentWillMount == "function" && u.UNSAFE_componentWillMount()), typeof u.componentDidMount == "function" && (t.flags |= 4194308)) : (typeof u.componentDidMount == "function" && (t.flags |= 4194308), t.memoizedProps = r, t.memoizedState = s), u.props = r, u.state = s, u.context = c, r = o) : (typeof u.componentDidMount == "function" && (t.flags |= 4194308), r = !1);
  } else {
    u = t.stateNode, ac(e, t), o = t.memoizedProps, c = t.type === t.elementType ? o : Ve(t.type, o), u.props = c, h = t.pendingProps, m = u.context, s = n.contextType, typeof s == "object" && s !== null ? s = $e(s) : (s = Ee(n) ? Gt : he.current, s = Nn(t, s));
    var S = n.getDerivedStateFromProps;
    (v = typeof S == "function" || typeof u.getSnapshotBeforeUpdate == "function") || typeof u.UNSAFE_componentWillReceiveProps != "function" && typeof u.componentWillReceiveProps != "function" || (o !== h || m !== s) && _s(t, u, r, s), St = !1, m = t.memoizedState, u.state = m, kl(t, r, u, l);
    var _ = t.memoizedState;
    o !== h || m !== _ || _e.current || St ? (typeof S == "function" && (iu(t, n, S, r), _ = t.memoizedState), (c = St || ks(t, n, c, r, m, _, s) || !1) ? (v || typeof u.UNSAFE_componentWillUpdate != "function" && typeof u.componentWillUpdate != "function" || (typeof u.componentWillUpdate == "function" && u.componentWillUpdate(r, _, s), typeof u.UNSAFE_componentWillUpdate == "function" && u.UNSAFE_componentWillUpdate(r, _, s)), typeof u.componentDidUpdate == "function" && (t.flags |= 4), typeof u.getSnapshotBeforeUpdate == "function" && (t.flags |= 1024)) : (typeof u.componentDidUpdate != "function" || o === e.memoizedProps && m === e.memoizedState || (t.flags |= 4), typeof u.getSnapshotBeforeUpdate != "function" || o === e.memoizedProps && m === e.memoizedState || (t.flags |= 1024), t.memoizedProps = r, t.memoizedState = _), u.props = r, u.state = _, u.context = s, r = c) : (typeof u.componentDidUpdate != "function" || o === e.memoizedProps && m === e.memoizedState || (t.flags |= 4), typeof u.getSnapshotBeforeUpdate != "function" || o === e.memoizedProps && m === e.memoizedState || (t.flags |= 1024), r = !1);
  }
  return au(e, t, n, r, i, l);
}
function au(e, t, n, r, l, i) {
  Rc(e, t);
  var u = (t.flags & 128) !== 0;
  if (!r && !u) return l && ps(t, n, !1), ht(e, t, i);
  r = t.stateNode, vp.current = t;
  var o = u && typeof n.getDerivedStateFromError != "function" ? null : r.render();
  return t.flags |= 1, e !== null && u ? (t.child = Pn(t, e.child, null, i), t.child = Pn(t, null, o, i)) : ve(e, t, o, i), t.memoizedState = r.state, l && ps(t, n, !0), t.child;
}
function Mc(e) {
  var t = e.stateNode;
  t.pendingContext ? ds(e, t.pendingContext, t.pendingContext !== t.context) : t.context && ds(e, t.context, !1), Ju(e, t.containerInfo);
}
function zs(e, t, n, r, l) {
  return jn(), Vu(l), t.flags |= 256, ve(e, t, n, r), t.child;
}
var cu = { dehydrated: null, treeContext: null, retryLane: 0 };
function fu(e) {
  return { baseLanes: e, cachePool: null, transitions: null };
}
function Fc(e, t, n) {
  var r = t.pendingProps, l = Y.current, i = !1, u = (t.flags & 128) !== 0, o;
  if ((o = u) || (o = e !== null && e.memoizedState === null ? !1 : (l & 2) !== 0), o ? (i = !0, t.flags &= -129) : (e === null || e.memoizedState !== null) && (l |= 1), H(Y, l & 1), e === null)
    return ru(t), e = t.memoizedState, e !== null && (e = e.dehydrated, e !== null) ? (t.mode & 1 ? e.data === "$!" ? t.lanes = 8 : t.lanes = 1073741824 : t.lanes = 1, null) : (u = r.children, e = r.fallback, i ? (r = t.mode, i = t.child, u = { mode: "hidden", children: u }, !(r & 1) && i !== null ? (i.childLanes = 0, i.pendingProps = u) : i = Bl(u, r, 0, null), e = Yt(e, r, n, null), i.return = t, e.return = t, i.sibling = e, t.child = i, t.child.memoizedState = fu(n), t.memoizedState = cu, e) : io(t, u));
  if (l = e.memoizedState, l !== null && (o = l.dehydrated, o !== null)) return yp(e, t, u, r, o, l, n);
  if (i) {
    i = r.fallback, u = t.mode, l = e.child, o = l.sibling;
    var s = { mode: "hidden", children: r.children };
    return !(u & 1) && t.child !== l ? (r = t.child, r.childLanes = 0, r.pendingProps = s, t.deletions = null) : (r = Ot(l, s), r.subtreeFlags = l.subtreeFlags & 14680064), o !== null ? i = Ot(o, i) : (i = Yt(i, u, n, null), i.flags |= 2), i.return = t, r.return = t, r.sibling = i, t.child = r, r = i, i = t.child, u = e.child.memoizedState, u = u === null ? fu(n) : { baseLanes: u.baseLanes | n, cachePool: null, transitions: u.transitions }, i.memoizedState = u, i.childLanes = e.childLanes & ~n, t.memoizedState = cu, r;
  }
  return i = e.child, e = i.sibling, r = Ot(i, { mode: "visible", children: r.children }), !(t.mode & 1) && (r.lanes = n), r.return = t, r.sibling = null, e !== null && (n = t.deletions, n === null ? (t.deletions = [e], t.flags |= 16) : n.push(e)), t.child = r, t.memoizedState = null, r;
}
function io(e, t) {
  return t = Bl({ mode: "visible", children: t }, e.mode, 0, null), t.return = e, e.child = t;
}
function Wr(e, t, n, r) {
  return r !== null && Vu(r), Pn(t, e.child, null, n), e = io(t, t.pendingProps.children), e.flags |= 2, t.memoizedState = null, e;
}
function yp(e, t, n, r, l, i, u) {
  if (n)
    return t.flags & 256 ? (t.flags &= -257, r = ki(Error(w(422))), Wr(e, t, u, r)) : t.memoizedState !== null ? (t.child = e.child, t.flags |= 128, null) : (i = r.fallback, l = t.mode, r = Bl({ mode: "visible", children: r.children }, l, 0, null), i = Yt(i, l, u, null), i.flags |= 2, r.return = t, i.return = t, r.sibling = i, t.child = r, t.mode & 1 && Pn(t, e.child, null, u), t.child.memoizedState = fu(u), t.memoizedState = cu, i);
  if (!(t.mode & 1)) return Wr(e, t, u, null);
  if (l.data === "$!") {
    if (r = l.nextSibling && l.nextSibling.dataset, r) var o = r.dgst;
    return r = o, i = Error(w(419)), r = ki(i, r, void 0), Wr(e, t, u, r);
  }
  if (o = (u & e.childLanes) !== 0, ke || o) {
    if (r = oe, r !== null) {
      switch (u & -u) {
        case 4:
          l = 2;
          break;
        case 16:
          l = 8;
          break;
        case 64:
        case 128:
        case 256:
        case 512:
        case 1024:
        case 2048:
        case 4096:
        case 8192:
        case 16384:
        case 32768:
        case 65536:
        case 131072:
        case 262144:
        case 524288:
        case 1048576:
        case 2097152:
        case 4194304:
        case 8388608:
        case 16777216:
        case 33554432:
        case 67108864:
          l = 32;
          break;
        case 536870912:
          l = 268435456;
          break;
        default:
          l = 0;
      }
      l = l & (r.suspendedLanes | u) ? 0 : l, l !== 0 && l !== i.retryLane && (i.retryLane = l, mt(e, l), Xe(r, e, l, -1));
    }
    return fo(), r = ki(Error(w(421))), Wr(e, t, u, r);
  }
  return l.data === "$?" ? (t.flags |= 128, t.child = e.child, t = Lp.bind(null, e), l._reactRetry = t, null) : (e = i.treeContext, Pe = Pt(l.nextSibling), ze = t, K = !0, Ye = null, e !== null && (Re[Me++] = at, Re[Me++] = ct, Re[Me++] = Xt, at = e.id, ct = e.overflow, Xt = t), t = io(t, r.children), t.flags |= 4096, t);
}
function Ls(e, t, n) {
  e.lanes |= t;
  var r = e.alternate;
  r !== null && (r.lanes |= t), lu(e.return, t, n);
}
function _i(e, t, n, r, l) {
  var i = e.memoizedState;
  i === null ? e.memoizedState = { isBackwards: t, rendering: null, renderingStartTime: 0, last: r, tail: n, tailMode: l } : (i.isBackwards = t, i.rendering = null, i.renderingStartTime = 0, i.last = r, i.tail = n, i.tailMode = l);
}
function Uc(e, t, n) {
  var r = t.pendingProps, l = r.revealOrder, i = r.tail;
  if (ve(e, t, r.children, n), r = Y.current, r & 2) r = r & 1 | 2, t.flags |= 128;
  else {
    if (e !== null && e.flags & 128) e: for (e = t.child; e !== null; ) {
      if (e.tag === 13) e.memoizedState !== null && Ls(e, n, t);
      else if (e.tag === 19) Ls(e, n, t);
      else if (e.child !== null) {
        e.child.return = e, e = e.child;
        continue;
      }
      if (e === t) break e;
      for (; e.sibling === null; ) {
        if (e.return === null || e.return === t) break e;
        e = e.return;
      }
      e.sibling.return = e.return, e = e.sibling;
    }
    r &= 1;
  }
  if (H(Y, r), !(t.mode & 1)) t.memoizedState = null;
  else switch (l) {
    case "forwards":
      for (n = t.child, l = null; n !== null; ) e = n.alternate, e !== null && _l(e) === null && (l = n), n = n.sibling;
      n = l, n === null ? (l = t.child, t.child = null) : (l = n.sibling, n.sibling = null), _i(t, !1, l, n, i);
      break;
    case "backwards":
      for (n = null, l = t.child, t.child = null; l !== null; ) {
        if (e = l.alternate, e !== null && _l(e) === null) {
          t.child = l;
          break;
        }
        e = l.sibling, l.sibling = n, n = l, l = e;
      }
      _i(t, !0, n, null, i);
      break;
    case "together":
      _i(t, !1, null, null, void 0);
      break;
    default:
      t.memoizedState = null;
  }
  return t.child;
}
function tl(e, t) {
  !(t.mode & 1) && e !== null && (e.alternate = null, t.alternate = null, t.flags |= 2);
}
function ht(e, t, n) {
  if (e !== null && (t.dependencies = e.dependencies), Jt |= t.lanes, !(n & t.childLanes)) return null;
  if (e !== null && t.child !== e.child) throw Error(w(153));
  if (t.child !== null) {
    for (e = t.child, n = Ot(e, e.pendingProps), t.child = n, n.return = t; e.sibling !== null; ) e = e.sibling, n = n.sibling = Ot(e, e.pendingProps), n.return = t;
    n.sibling = null;
  }
  return t.child;
}
function gp(e, t, n) {
  switch (t.tag) {
    case 3:
      Mc(t), jn();
      break;
    case 5:
      cc(t);
      break;
    case 1:
      Ee(t.type) && vl(t);
      break;
    case 4:
      Ju(t, t.stateNode.containerInfo);
      break;
    case 10:
      var r = t.type._context, l = t.memoizedProps.value;
      H(wl, r._currentValue), r._currentValue = l;
      break;
    case 13:
      if (r = t.memoizedState, r !== null)
        return r.dehydrated !== null ? (H(Y, Y.current & 1), t.flags |= 128, null) : n & t.child.childLanes ? Fc(e, t, n) : (H(Y, Y.current & 1), e = ht(e, t, n), e !== null ? e.sibling : null);
      H(Y, Y.current & 1);
      break;
    case 19:
      if (r = (n & t.childLanes) !== 0, e.flags & 128) {
        if (r) return Uc(e, t, n);
        t.flags |= 128;
      }
      if (l = t.memoizedState, l !== null && (l.rendering = null, l.tail = null, l.lastEffect = null), H(Y, Y.current), r) break;
      return null;
    case 22:
    case 23:
      return t.lanes = 0, Ic(e, t, n);
  }
  return ht(e, t, n);
}
var $c, du, Ac, Bc;
$c = function(e, t) {
  for (var n = t.child; n !== null; ) {
    if (n.tag === 5 || n.tag === 6) e.appendChild(n.stateNode);
    else if (n.tag !== 4 && n.child !== null) {
      n.child.return = n, n = n.child;
      continue;
    }
    if (n === t) break;
    for (; n.sibling === null; ) {
      if (n.return === null || n.return === t) return;
      n = n.return;
    }
    n.sibling.return = n.return, n = n.sibling;
  }
};
du = function() {
};
Ac = function(e, t, n, r) {
  var l = e.memoizedProps;
  if (l !== r) {
    e = t.stateNode, Vt(nt.current);
    var i = null;
    switch (n) {
      case "input":
        l = Ii(e, l), r = Ii(e, r), i = [];
        break;
      case "select":
        l = X({}, l, { value: void 0 }), r = X({}, r, { value: void 0 }), i = [];
        break;
      case "textarea":
        l = Fi(e, l), r = Fi(e, r), i = [];
        break;
      default:
        typeof l.onClick != "function" && typeof r.onClick == "function" && (e.onclick = ml);
    }
    $i(n, r);
    var u;
    n = null;
    for (c in l) if (!r.hasOwnProperty(c) && l.hasOwnProperty(c) && l[c] != null) if (c === "style") {
      var o = l[c];
      for (u in o) o.hasOwnProperty(u) && (n || (n = {}), n[u] = "");
    } else c !== "dangerouslySetInnerHTML" && c !== "children" && c !== "suppressContentEditableWarning" && c !== "suppressHydrationWarning" && c !== "autoFocus" && (or.hasOwnProperty(c) ? i || (i = []) : (i = i || []).push(c, null));
    for (c in r) {
      var s = r[c];
      if (o = l != null ? l[c] : void 0, r.hasOwnProperty(c) && s !== o && (s != null || o != null)) if (c === "style") if (o) {
        for (u in o) !o.hasOwnProperty(u) || s && s.hasOwnProperty(u) || (n || (n = {}), n[u] = "");
        for (u in s) s.hasOwnProperty(u) && o[u] !== s[u] && (n || (n = {}), n[u] = s[u]);
      } else n || (i || (i = []), i.push(
        c,
        n
      )), n = s;
      else c === "dangerouslySetInnerHTML" ? (s = s ? s.__html : void 0, o = o ? o.__html : void 0, s != null && o !== s && (i = i || []).push(c, s)) : c === "children" ? typeof s != "string" && typeof s != "number" || (i = i || []).push(c, "" + s) : c !== "suppressContentEditableWarning" && c !== "suppressHydrationWarning" && (or.hasOwnProperty(c) ? (s != null && c === "onScroll" && Q("scroll", e), i || o === s || (i = [])) : (i = i || []).push(c, s));
    }
    n && (i = i || []).push("style", n);
    var c = i;
    (t.updateQueue = c) && (t.flags |= 4);
  }
};
Bc = function(e, t, n, r) {
  n !== r && (t.flags |= 4);
};
function Kn(e, t) {
  if (!K) switch (e.tailMode) {
    case "hidden":
      t = e.tail;
      for (var n = null; t !== null; ) t.alternate !== null && (n = t), t = t.sibling;
      n === null ? e.tail = null : n.sibling = null;
      break;
    case "collapsed":
      n = e.tail;
      for (var r = null; n !== null; ) n.alternate !== null && (r = n), n = n.sibling;
      r === null ? t || e.tail === null ? e.tail = null : e.tail.sibling = null : r.sibling = null;
  }
}
function pe(e) {
  var t = e.alternate !== null && e.alternate.child === e.child, n = 0, r = 0;
  if (t) for (var l = e.child; l !== null; ) n |= l.lanes | l.childLanes, r |= l.subtreeFlags & 14680064, r |= l.flags & 14680064, l.return = e, l = l.sibling;
  else for (l = e.child; l !== null; ) n |= l.lanes | l.childLanes, r |= l.subtreeFlags, r |= l.flags, l.return = e, l = l.sibling;
  return e.subtreeFlags |= r, e.childLanes = n, t;
}
function wp(e, t, n) {
  var r = t.pendingProps;
  switch (Qu(t), t.tag) {
    case 2:
    case 16:
    case 15:
    case 0:
    case 11:
    case 7:
    case 8:
    case 12:
    case 9:
    case 14:
      return pe(t), null;
    case 1:
      return Ee(t.type) && hl(), pe(t), null;
    case 3:
      return r = t.stateNode, zn(), V(_e), V(he), bu(), r.pendingContext && (r.context = r.pendingContext, r.pendingContext = null), (e === null || e.child === null) && (Br(t) ? t.flags |= 4 : e === null || e.memoizedState.isDehydrated && !(t.flags & 256) || (t.flags |= 1024, Ye !== null && (Su(Ye), Ye = null))), du(e, t), pe(t), null;
    case 5:
      qu(t);
      var l = Vt(wr.current);
      if (n = t.type, e !== null && t.stateNode != null) Ac(e, t, n, r, l), e.ref !== t.ref && (t.flags |= 512, t.flags |= 2097152);
      else {
        if (!r) {
          if (t.stateNode === null) throw Error(w(166));
          return pe(t), null;
        }
        if (e = Vt(nt.current), Br(t)) {
          r = t.stateNode, n = t.type;
          var i = t.memoizedProps;
          switch (r[et] = t, r[yr] = i, e = (t.mode & 1) !== 0, n) {
            case "dialog":
              Q("cancel", r), Q("close", r);
              break;
            case "iframe":
            case "object":
            case "embed":
              Q("load", r);
              break;
            case "video":
            case "audio":
              for (l = 0; l < Jn.length; l++) Q(Jn[l], r);
              break;
            case "source":
              Q("error", r);
              break;
            case "img":
            case "image":
            case "link":
              Q(
                "error",
                r
              ), Q("load", r);
              break;
            case "details":
              Q("toggle", r);
              break;
            case "input":
              $o(r, i), Q("invalid", r);
              break;
            case "select":
              r._wrapperState = { wasMultiple: !!i.multiple }, Q("invalid", r);
              break;
            case "textarea":
              Bo(r, i), Q("invalid", r);
          }
          $i(n, i), l = null;
          for (var u in i) if (i.hasOwnProperty(u)) {
            var o = i[u];
            u === "children" ? typeof o == "string" ? r.textContent !== o && (i.suppressHydrationWarning !== !0 && Ar(r.textContent, o, e), l = ["children", o]) : typeof o == "number" && r.textContent !== "" + o && (i.suppressHydrationWarning !== !0 && Ar(
              r.textContent,
              o,
              e
            ), l = ["children", "" + o]) : or.hasOwnProperty(u) && o != null && u === "onScroll" && Q("scroll", r);
          }
          switch (n) {
            case "input":
              Or(r), Ao(r, i, !0);
              break;
            case "textarea":
              Or(r), Ho(r);
              break;
            case "select":
            case "option":
              break;
            default:
              typeof i.onClick == "function" && (r.onclick = ml);
          }
          r = l, t.updateQueue = r, r !== null && (t.flags |= 4);
        } else {
          u = l.nodeType === 9 ? l : l.ownerDocument, e === "http://www.w3.org/1999/xhtml" && (e = ha(n)), e === "http://www.w3.org/1999/xhtml" ? n === "script" ? (e = u.createElement("div"), e.innerHTML = "<script><\/script>", e = e.removeChild(e.firstChild)) : typeof r.is == "string" ? e = u.createElement(n, { is: r.is }) : (e = u.createElement(n), n === "select" && (u = e, r.multiple ? u.multiple = !0 : r.size && (u.size = r.size))) : e = u.createElementNS(e, n), e[et] = t, e[yr] = r, $c(e, t, !1, !1), t.stateNode = e;
          e: {
            switch (u = Ai(n, r), n) {
              case "dialog":
                Q("cancel", e), Q("close", e), l = r;
                break;
              case "iframe":
              case "object":
              case "embed":
                Q("load", e), l = r;
                break;
              case "video":
              case "audio":
                for (l = 0; l < Jn.length; l++) Q(Jn[l], e);
                l = r;
                break;
              case "source":
                Q("error", e), l = r;
                break;
              case "img":
              case "image":
              case "link":
                Q(
                  "error",
                  e
                ), Q("load", e), l = r;
                break;
              case "details":
                Q("toggle", e), l = r;
                break;
              case "input":
                $o(e, r), l = Ii(e, r), Q("invalid", e);
                break;
              case "option":
                l = r;
                break;
              case "select":
                e._wrapperState = { wasMultiple: !!r.multiple }, l = X({}, r, { value: void 0 }), Q("invalid", e);
                break;
              case "textarea":
                Bo(e, r), l = Fi(e, r), Q("invalid", e);
                break;
              default:
                l = r;
            }
            $i(n, l), o = l;
            for (i in o) if (o.hasOwnProperty(i)) {
              var s = o[i];
              i === "style" ? ga(e, s) : i === "dangerouslySetInnerHTML" ? (s = s ? s.__html : void 0, s != null && va(e, s)) : i === "children" ? typeof s == "string" ? (n !== "textarea" || s !== "") && sr(e, s) : typeof s == "number" && sr(e, "" + s) : i !== "suppressContentEditableWarning" && i !== "suppressHydrationWarning" && i !== "autoFocus" && (or.hasOwnProperty(i) ? s != null && i === "onScroll" && Q("scroll", e) : s != null && zu(e, i, s, u));
            }
            switch (n) {
              case "input":
                Or(e), Ao(e, r, !1);
                break;
              case "textarea":
                Or(e), Ho(e);
                break;
              case "option":
                r.value != null && e.setAttribute("value", "" + Dt(r.value));
                break;
              case "select":
                e.multiple = !!r.multiple, i = r.value, i != null ? wn(e, !!r.multiple, i, !1) : r.defaultValue != null && wn(
                  e,
                  !!r.multiple,
                  r.defaultValue,
                  !0
                );
                break;
              default:
                typeof l.onClick == "function" && (e.onclick = ml);
            }
            switch (n) {
              case "button":
              case "input":
              case "select":
              case "textarea":
                r = !!r.autoFocus;
                break e;
              case "img":
                r = !0;
                break e;
              default:
                r = !1;
            }
          }
          r && (t.flags |= 4);
        }
        t.ref !== null && (t.flags |= 512, t.flags |= 2097152);
      }
      return pe(t), null;
    case 6:
      if (e && t.stateNode != null) Bc(e, t, e.memoizedProps, r);
      else {
        if (typeof r != "string" && t.stateNode === null) throw Error(w(166));
        if (n = Vt(wr.current), Vt(nt.current), Br(t)) {
          if (r = t.stateNode, n = t.memoizedProps, r[et] = t, (i = r.nodeValue !== n) && (e = ze, e !== null)) switch (e.tag) {
            case 3:
              Ar(r.nodeValue, n, (e.mode & 1) !== 0);
              break;
            case 5:
              e.memoizedProps.suppressHydrationWarning !== !0 && Ar(r.nodeValue, n, (e.mode & 1) !== 0);
          }
          i && (t.flags |= 4);
        } else r = (n.nodeType === 9 ? n : n.ownerDocument).createTextNode(r), r[et] = t, t.stateNode = r;
      }
      return pe(t), null;
    case 13:
      if (V(Y), r = t.memoizedState, e === null || e.memoizedState !== null && e.memoizedState.dehydrated !== null) {
        if (K && Pe !== null && t.mode & 1 && !(t.flags & 128)) ic(), jn(), t.flags |= 98560, i = !1;
        else if (i = Br(t), r !== null && r.dehydrated !== null) {
          if (e === null) {
            if (!i) throw Error(w(318));
            if (i = t.memoizedState, i = i !== null ? i.dehydrated : null, !i) throw Error(w(317));
            i[et] = t;
          } else jn(), !(t.flags & 128) && (t.memoizedState = null), t.flags |= 4;
          pe(t), i = !1;
        } else Ye !== null && (Su(Ye), Ye = null), i = !0;
        if (!i) return t.flags & 65536 ? t : null;
      }
      return t.flags & 128 ? (t.lanes = n, t) : (r = r !== null, r !== (e !== null && e.memoizedState !== null) && r && (t.child.flags |= 8192, t.mode & 1 && (e === null || Y.current & 1 ? ie === 0 && (ie = 3) : fo())), t.updateQueue !== null && (t.flags |= 4), pe(t), null);
    case 4:
      return zn(), du(e, t), e === null && hr(t.stateNode.containerInfo), pe(t), null;
    case 10:
      return Gu(t.type._context), pe(t), null;
    case 17:
      return Ee(t.type) && hl(), pe(t), null;
    case 19:
      if (V(Y), i = t.memoizedState, i === null) return pe(t), null;
      if (r = (t.flags & 128) !== 0, u = i.rendering, u === null) if (r) Kn(i, !1);
      else {
        if (ie !== 0 || e !== null && e.flags & 128) for (e = t.child; e !== null; ) {
          if (u = _l(e), u !== null) {
            for (t.flags |= 128, Kn(i, !1), r = u.updateQueue, r !== null && (t.updateQueue = r, t.flags |= 4), t.subtreeFlags = 0, r = n, n = t.child; n !== null; ) i = n, e = r, i.flags &= 14680066, u = i.alternate, u === null ? (i.childLanes = 0, i.lanes = e, i.child = null, i.subtreeFlags = 0, i.memoizedProps = null, i.memoizedState = null, i.updateQueue = null, i.dependencies = null, i.stateNode = null) : (i.childLanes = u.childLanes, i.lanes = u.lanes, i.child = u.child, i.subtreeFlags = 0, i.deletions = null, i.memoizedProps = u.memoizedProps, i.memoizedState = u.memoizedState, i.updateQueue = u.updateQueue, i.type = u.type, e = u.dependencies, i.dependencies = e === null ? null : { lanes: e.lanes, firstContext: e.firstContext }), n = n.sibling;
            return H(Y, Y.current & 1 | 2), t.child;
          }
          e = e.sibling;
        }
        i.tail !== null && ee() > Tn && (t.flags |= 128, r = !0, Kn(i, !1), t.lanes = 4194304);
      }
      else {
        if (!r) if (e = _l(u), e !== null) {
          if (t.flags |= 128, r = !0, n = e.updateQueue, n !== null && (t.updateQueue = n, t.flags |= 4), Kn(i, !0), i.tail === null && i.tailMode === "hidden" && !u.alternate && !K) return pe(t), null;
        } else 2 * ee() - i.renderingStartTime > Tn && n !== 1073741824 && (t.flags |= 128, r = !0, Kn(i, !1), t.lanes = 4194304);
        i.isBackwards ? (u.sibling = t.child, t.child = u) : (n = i.last, n !== null ? n.sibling = u : t.child = u, i.last = u);
      }
      return i.tail !== null ? (t = i.tail, i.rendering = t, i.tail = t.sibling, i.renderingStartTime = ee(), t.sibling = null, n = Y.current, H(Y, r ? n & 1 | 2 : n & 1), t) : (pe(t), null);
    case 22:
    case 23:
      return co(), r = t.memoizedState !== null, e !== null && e.memoizedState !== null !== r && (t.flags |= 8192), r && t.mode & 1 ? je & 1073741824 && (pe(t), t.subtreeFlags & 6 && (t.flags |= 8192)) : pe(t), null;
    case 24:
      return null;
    case 25:
      return null;
  }
  throw Error(w(156, t.tag));
}
function Sp(e, t) {
  switch (Qu(t), t.tag) {
    case 1:
      return Ee(t.type) && hl(), e = t.flags, e & 65536 ? (t.flags = e & -65537 | 128, t) : null;
    case 3:
      return zn(), V(_e), V(he), bu(), e = t.flags, e & 65536 && !(e & 128) ? (t.flags = e & -65537 | 128, t) : null;
    case 5:
      return qu(t), null;
    case 13:
      if (V(Y), e = t.memoizedState, e !== null && e.dehydrated !== null) {
        if (t.alternate === null) throw Error(w(340));
        jn();
      }
      return e = t.flags, e & 65536 ? (t.flags = e & -65537 | 128, t) : null;
    case 19:
      return V(Y), null;
    case 4:
      return zn(), null;
    case 10:
      return Gu(t.type._context), null;
    case 22:
    case 23:
      return co(), null;
    case 24:
      return null;
    default:
      return null;
  }
}
var Qr = !1, me = !1, kp = typeof WeakSet == "function" ? WeakSet : Set, N = null;
function yn(e, t) {
  var n = e.ref;
  if (n !== null) if (typeof n == "function") try {
    n(null);
  } catch (r) {
    q(e, t, r);
  }
  else n.current = null;
}
function pu(e, t, n) {
  try {
    n();
  } catch (r) {
    q(e, t, r);
  }
}
var Ts = !1;
function _p(e, t) {
  if (Zi = fl, e = Ka(), Hu(e)) {
    if ("selectionStart" in e) var n = { start: e.selectionStart, end: e.selectionEnd };
    else e: {
      n = (n = e.ownerDocument) && n.defaultView || window;
      var r = n.getSelection && n.getSelection();
      if (r && r.rangeCount !== 0) {
        n = r.anchorNode;
        var l = r.anchorOffset, i = r.focusNode;
        r = r.focusOffset;
        try {
          n.nodeType, i.nodeType;
        } catch {
          n = null;
          break e;
        }
        var u = 0, o = -1, s = -1, c = 0, v = 0, h = e, m = null;
        t: for (; ; ) {
          for (var S; h !== n || l !== 0 && h.nodeType !== 3 || (o = u + l), h !== i || r !== 0 && h.nodeType !== 3 || (s = u + r), h.nodeType === 3 && (u += h.nodeValue.length), (S = h.firstChild) !== null; )
            m = h, h = S;
          for (; ; ) {
            if (h === e) break t;
            if (m === n && ++c === l && (o = u), m === i && ++v === r && (s = u), (S = h.nextSibling) !== null) break;
            h = m, m = h.parentNode;
          }
          h = S;
        }
        n = o === -1 || s === -1 ? null : { start: o, end: s };
      } else n = null;
    }
    n = n || { start: 0, end: 0 };
  } else n = null;
  for (Ji = { focusedElem: e, selectionRange: n }, fl = !1, N = t; N !== null; ) if (t = N, e = t.child, (t.subtreeFlags & 1028) !== 0 && e !== null) e.return = t, N = e;
  else for (; N !== null; ) {
    t = N;
    try {
      var _ = t.alternate;
      if (t.flags & 1024) switch (t.tag) {
        case 0:
        case 11:
        case 15:
          break;
        case 1:
          if (_ !== null) {
            var x = _.memoizedProps, O = _.memoizedState, f = t.stateNode, a = f.getSnapshotBeforeUpdate(t.elementType === t.type ? x : Ve(t.type, x), O);
            f.__reactInternalSnapshotBeforeUpdate = a;
          }
          break;
        case 3:
          var d = t.stateNode.containerInfo;
          d.nodeType === 1 ? d.textContent = "" : d.nodeType === 9 && d.documentElement && d.removeChild(d.documentElement);
          break;
        case 5:
        case 6:
        case 4:
        case 17:
          break;
        default:
          throw Error(w(163));
      }
    } catch (g) {
      q(t, t.return, g);
    }
    if (e = t.sibling, e !== null) {
      e.return = t.return, N = e;
      break;
    }
    N = t.return;
  }
  return _ = Ts, Ts = !1, _;
}
function lr(e, t, n) {
  var r = t.updateQueue;
  if (r = r !== null ? r.lastEffect : null, r !== null) {
    var l = r = r.next;
    do {
      if ((l.tag & e) === e) {
        var i = l.destroy;
        l.destroy = void 0, i !== void 0 && pu(t, n, i);
      }
      l = l.next;
    } while (l !== r);
  }
}
function $l(e, t) {
  if (t = t.updateQueue, t = t !== null ? t.lastEffect : null, t !== null) {
    var n = t = t.next;
    do {
      if ((n.tag & e) === e) {
        var r = n.create;
        n.destroy = r();
      }
      n = n.next;
    } while (n !== t);
  }
}
function mu(e) {
  var t = e.ref;
  if (t !== null) {
    var n = e.stateNode;
    switch (e.tag) {
      case 5:
        e = n;
        break;
      default:
        e = n;
    }
    typeof t == "function" ? t(e) : t.current = e;
  }
}
function Hc(e) {
  var t = e.alternate;
  t !== null && (e.alternate = null, Hc(t)), e.child = null, e.deletions = null, e.sibling = null, e.tag === 5 && (t = e.stateNode, t !== null && (delete t[et], delete t[yr], delete t[eu], delete t[lp], delete t[ip])), e.stateNode = null, e.return = null, e.dependencies = null, e.memoizedProps = null, e.memoizedState = null, e.pendingProps = null, e.stateNode = null, e.updateQueue = null;
}
function Wc(e) {
  return e.tag === 5 || e.tag === 3 || e.tag === 4;
}
function Os(e) {
  e: for (; ; ) {
    for (; e.sibling === null; ) {
      if (e.return === null || Wc(e.return)) return null;
      e = e.return;
    }
    for (e.sibling.return = e.return, e = e.sibling; e.tag !== 5 && e.tag !== 6 && e.tag !== 18; ) {
      if (e.flags & 2 || e.child === null || e.tag === 4) continue e;
      e.child.return = e, e = e.child;
    }
    if (!(e.flags & 2)) return e.stateNode;
  }
}
function hu(e, t, n) {
  var r = e.tag;
  if (r === 5 || r === 6) e = e.stateNode, t ? n.nodeType === 8 ? n.parentNode.insertBefore(e, t) : n.insertBefore(e, t) : (n.nodeType === 8 ? (t = n.parentNode, t.insertBefore(e, n)) : (t = n, t.appendChild(e)), n = n._reactRootContainer, n != null || t.onclick !== null || (t.onclick = ml));
  else if (r !== 4 && (e = e.child, e !== null)) for (hu(e, t, n), e = e.sibling; e !== null; ) hu(e, t, n), e = e.sibling;
}
function vu(e, t, n) {
  var r = e.tag;
  if (r === 5 || r === 6) e = e.stateNode, t ? n.insertBefore(e, t) : n.appendChild(e);
  else if (r !== 4 && (e = e.child, e !== null)) for (vu(e, t, n), e = e.sibling; e !== null; ) vu(e, t, n), e = e.sibling;
}
var se = null, Ke = !1;
function gt(e, t, n) {
  for (n = n.child; n !== null; ) Qc(e, t, n), n = n.sibling;
}
function Qc(e, t, n) {
  if (tt && typeof tt.onCommitFiberUnmount == "function") try {
    tt.onCommitFiberUnmount(Tl, n);
  } catch {
  }
  switch (n.tag) {
    case 5:
      me || yn(n, t);
    case 6:
      var r = se, l = Ke;
      se = null, gt(e, t, n), se = r, Ke = l, se !== null && (Ke ? (e = se, n = n.stateNode, e.nodeType === 8 ? e.parentNode.removeChild(n) : e.removeChild(n)) : se.removeChild(n.stateNode));
      break;
    case 18:
      se !== null && (Ke ? (e = se, n = n.stateNode, e.nodeType === 8 ? hi(e.parentNode, n) : e.nodeType === 1 && hi(e, n), dr(e)) : hi(se, n.stateNode));
      break;
    case 4:
      r = se, l = Ke, se = n.stateNode.containerInfo, Ke = !0, gt(e, t, n), se = r, Ke = l;
      break;
    case 0:
    case 11:
    case 14:
    case 15:
      if (!me && (r = n.updateQueue, r !== null && (r = r.lastEffect, r !== null))) {
        l = r = r.next;
        do {
          var i = l, u = i.destroy;
          i = i.tag, u !== void 0 && (i & 2 || i & 4) && pu(n, t, u), l = l.next;
        } while (l !== r);
      }
      gt(e, t, n);
      break;
    case 1:
      if (!me && (yn(n, t), r = n.stateNode, typeof r.componentWillUnmount == "function")) try {
        r.props = n.memoizedProps, r.state = n.memoizedState, r.componentWillUnmount();
      } catch (o) {
        q(n, t, o);
      }
      gt(e, t, n);
      break;
    case 21:
      gt(e, t, n);
      break;
    case 22:
      n.mode & 1 ? (me = (r = me) || n.memoizedState !== null, gt(e, t, n), me = r) : gt(e, t, n);
      break;
    default:
      gt(e, t, n);
  }
}
function Ds(e) {
  var t = e.updateQueue;
  if (t !== null) {
    e.updateQueue = null;
    var n = e.stateNode;
    n === null && (n = e.stateNode = new kp()), t.forEach(function(r) {
      var l = Tp.bind(null, e, r);
      n.has(r) || (n.add(r), r.then(l, l));
    });
  }
}
function Qe(e, t) {
  var n = t.deletions;
  if (n !== null) for (var r = 0; r < n.length; r++) {
    var l = n[r];
    try {
      var i = e, u = t, o = u;
      e: for (; o !== null; ) {
        switch (o.tag) {
          case 5:
            se = o.stateNode, Ke = !1;
            break e;
          case 3:
            se = o.stateNode.containerInfo, Ke = !0;
            break e;
          case 4:
            se = o.stateNode.containerInfo, Ke = !0;
            break e;
        }
        o = o.return;
      }
      if (se === null) throw Error(w(160));
      Qc(i, u, l), se = null, Ke = !1;
      var s = l.alternate;
      s !== null && (s.return = null), l.return = null;
    } catch (c) {
      q(l, t, c);
    }
  }
  if (t.subtreeFlags & 12854) for (t = t.child; t !== null; ) Vc(t, e), t = t.sibling;
}
function Vc(e, t) {
  var n = e.alternate, r = e.flags;
  switch (e.tag) {
    case 0:
    case 11:
    case 14:
    case 15:
      if (Qe(t, e), qe(e), r & 4) {
        try {
          lr(3, e, e.return), $l(3, e);
        } catch (x) {
          q(e, e.return, x);
        }
        try {
          lr(5, e, e.return);
        } catch (x) {
          q(e, e.return, x);
        }
      }
      break;
    case 1:
      Qe(t, e), qe(e), r & 512 && n !== null && yn(n, n.return);
      break;
    case 5:
      if (Qe(t, e), qe(e), r & 512 && n !== null && yn(n, n.return), e.flags & 32) {
        var l = e.stateNode;
        try {
          sr(l, "");
        } catch (x) {
          q(e, e.return, x);
        }
      }
      if (r & 4 && (l = e.stateNode, l != null)) {
        var i = e.memoizedProps, u = n !== null ? n.memoizedProps : i, o = e.type, s = e.updateQueue;
        if (e.updateQueue = null, s !== null) try {
          o === "input" && i.type === "radio" && i.name != null && pa(l, i), Ai(o, u);
          var c = Ai(o, i);
          for (u = 0; u < s.length; u += 2) {
            var v = s[u], h = s[u + 1];
            v === "style" ? ga(l, h) : v === "dangerouslySetInnerHTML" ? va(l, h) : v === "children" ? sr(l, h) : zu(l, v, h, c);
          }
          switch (o) {
            case "input":
              Ri(l, i);
              break;
            case "textarea":
              ma(l, i);
              break;
            case "select":
              var m = l._wrapperState.wasMultiple;
              l._wrapperState.wasMultiple = !!i.multiple;
              var S = i.value;
              S != null ? wn(l, !!i.multiple, S, !1) : m !== !!i.multiple && (i.defaultValue != null ? wn(
                l,
                !!i.multiple,
                i.defaultValue,
                !0
              ) : wn(l, !!i.multiple, i.multiple ? [] : "", !1));
          }
          l[yr] = i;
        } catch (x) {
          q(e, e.return, x);
        }
      }
      break;
    case 6:
      if (Qe(t, e), qe(e), r & 4) {
        if (e.stateNode === null) throw Error(w(162));
        l = e.stateNode, i = e.memoizedProps;
        try {
          l.nodeValue = i;
        } catch (x) {
          q(e, e.return, x);
        }
      }
      break;
    case 3:
      if (Qe(t, e), qe(e), r & 4 && n !== null && n.memoizedState.isDehydrated) try {
        dr(t.containerInfo);
      } catch (x) {
        q(e, e.return, x);
      }
      break;
    case 4:
      Qe(t, e), qe(e);
      break;
    case 13:
      Qe(t, e), qe(e), l = e.child, l.flags & 8192 && (i = l.memoizedState !== null, l.stateNode.isHidden = i, !i || l.alternate !== null && l.alternate.memoizedState !== null || (so = ee())), r & 4 && Ds(e);
      break;
    case 22:
      if (v = n !== null && n.memoizedState !== null, e.mode & 1 ? (me = (c = me) || v, Qe(t, e), me = c) : Qe(t, e), qe(e), r & 8192) {
        if (c = e.memoizedState !== null, (e.stateNode.isHidden = c) && !v && e.mode & 1) for (N = e, v = e.child; v !== null; ) {
          for (h = N = v; N !== null; ) {
            switch (m = N, S = m.child, m.tag) {
              case 0:
              case 11:
              case 14:
              case 15:
                lr(4, m, m.return);
                break;
              case 1:
                yn(m, m.return);
                var _ = m.stateNode;
                if (typeof _.componentWillUnmount == "function") {
                  r = m, n = m.return;
                  try {
                    t = r, _.props = t.memoizedProps, _.state = t.memoizedState, _.componentWillUnmount();
                  } catch (x) {
                    q(r, n, x);
                  }
                }
                break;
              case 5:
                yn(m, m.return);
                break;
              case 22:
                if (m.memoizedState !== null) {
                  Rs(h);
                  continue;
                }
            }
            S !== null ? (S.return = m, N = S) : Rs(h);
          }
          v = v.sibling;
        }
        e: for (v = null, h = e; ; ) {
          if (h.tag === 5) {
            if (v === null) {
              v = h;
              try {
                l = h.stateNode, c ? (i = l.style, typeof i.setProperty == "function" ? i.setProperty("display", "none", "important") : i.display = "none") : (o = h.stateNode, s = h.memoizedProps.style, u = s != null && s.hasOwnProperty("display") ? s.display : null, o.style.display = ya("display", u));
              } catch (x) {
                q(e, e.return, x);
              }
            }
          } else if (h.tag === 6) {
            if (v === null) try {
              h.stateNode.nodeValue = c ? "" : h.memoizedProps;
            } catch (x) {
              q(e, e.return, x);
            }
          } else if ((h.tag !== 22 && h.tag !== 23 || h.memoizedState === null || h === e) && h.child !== null) {
            h.child.return = h, h = h.child;
            continue;
          }
          if (h === e) break e;
          for (; h.sibling === null; ) {
            if (h.return === null || h.return === e) break e;
            v === h && (v = null), h = h.return;
          }
          v === h && (v = null), h.sibling.return = h.return, h = h.sibling;
        }
      }
      break;
    case 19:
      Qe(t, e), qe(e), r & 4 && Ds(e);
      break;
    case 21:
      break;
    default:
      Qe(
        t,
        e
      ), qe(e);
  }
}
function qe(e) {
  var t = e.flags;
  if (t & 2) {
    try {
      e: {
        for (var n = e.return; n !== null; ) {
          if (Wc(n)) {
            var r = n;
            break e;
          }
          n = n.return;
        }
        throw Error(w(160));
      }
      switch (r.tag) {
        case 5:
          var l = r.stateNode;
          r.flags & 32 && (sr(l, ""), r.flags &= -33);
          var i = Os(e);
          vu(e, i, l);
          break;
        case 3:
        case 4:
          var u = r.stateNode.containerInfo, o = Os(e);
          hu(e, o, u);
          break;
        default:
          throw Error(w(161));
      }
    } catch (s) {
      q(e, e.return, s);
    }
    e.flags &= -3;
  }
  t & 4096 && (e.flags &= -4097);
}
function Ep(e, t, n) {
  N = e, Kc(e);
}
function Kc(e, t, n) {
  for (var r = (e.mode & 1) !== 0; N !== null; ) {
    var l = N, i = l.child;
    if (l.tag === 22 && r) {
      var u = l.memoizedState !== null || Qr;
      if (!u) {
        var o = l.alternate, s = o !== null && o.memoizedState !== null || me;
        o = Qr;
        var c = me;
        if (Qr = u, (me = s) && !c) for (N = l; N !== null; ) u = N, s = u.child, u.tag === 22 && u.memoizedState !== null ? Ms(l) : s !== null ? (s.return = u, N = s) : Ms(l);
        for (; i !== null; ) N = i, Kc(i), i = i.sibling;
        N = l, Qr = o, me = c;
      }
      Is(e);
    } else l.subtreeFlags & 8772 && i !== null ? (i.return = l, N = i) : Is(e);
  }
}
function Is(e) {
  for (; N !== null; ) {
    var t = N;
    if (t.flags & 8772) {
      var n = t.alternate;
      try {
        if (t.flags & 8772) switch (t.tag) {
          case 0:
          case 11:
          case 15:
            me || $l(5, t);
            break;
          case 1:
            var r = t.stateNode;
            if (t.flags & 4 && !me) if (n === null) r.componentDidMount();
            else {
              var l = t.elementType === t.type ? n.memoizedProps : Ve(t.type, n.memoizedProps);
              r.componentDidUpdate(l, n.memoizedState, r.__reactInternalSnapshotBeforeUpdate);
            }
            var i = t.updateQueue;
            i !== null && gs(t, i, r);
            break;
          case 3:
            var u = t.updateQueue;
            if (u !== null) {
              if (n = null, t.child !== null) switch (t.child.tag) {
                case 5:
                  n = t.child.stateNode;
                  break;
                case 1:
                  n = t.child.stateNode;
              }
              gs(t, u, n);
            }
            break;
          case 5:
            var o = t.stateNode;
            if (n === null && t.flags & 4) {
              n = o;
              var s = t.memoizedProps;
              switch (t.type) {
                case "button":
                case "input":
                case "select":
                case "textarea":
                  s.autoFocus && n.focus();
                  break;
                case "img":
                  s.src && (n.src = s.src);
              }
            }
            break;
          case 6:
            break;
          case 4:
            break;
          case 12:
            break;
          case 13:
            if (t.memoizedState === null) {
              var c = t.alternate;
              if (c !== null) {
                var v = c.memoizedState;
                if (v !== null) {
                  var h = v.dehydrated;
                  h !== null && dr(h);
                }
              }
            }
            break;
          case 19:
          case 17:
          case 21:
          case 22:
          case 23:
          case 25:
            break;
          default:
            throw Error(w(163));
        }
        me || t.flags & 512 && mu(t);
      } catch (m) {
        q(t, t.return, m);
      }
    }
    if (t === e) {
      N = null;
      break;
    }
    if (n = t.sibling, n !== null) {
      n.return = t.return, N = n;
      break;
    }
    N = t.return;
  }
}
function Rs(e) {
  for (; N !== null; ) {
    var t = N;
    if (t === e) {
      N = null;
      break;
    }
    var n = t.sibling;
    if (n !== null) {
      n.return = t.return, N = n;
      break;
    }
    N = t.return;
  }
}
function Ms(e) {
  for (; N !== null; ) {
    var t = N;
    try {
      switch (t.tag) {
        case 0:
        case 11:
        case 15:
          var n = t.return;
          try {
            $l(4, t);
          } catch (s) {
            q(t, n, s);
          }
          break;
        case 1:
          var r = t.stateNode;
          if (typeof r.componentDidMount == "function") {
            var l = t.return;
            try {
              r.componentDidMount();
            } catch (s) {
              q(t, l, s);
            }
          }
          var i = t.return;
          try {
            mu(t);
          } catch (s) {
            q(t, i, s);
          }
          break;
        case 5:
          var u = t.return;
          try {
            mu(t);
          } catch (s) {
            q(t, u, s);
          }
      }
    } catch (s) {
      q(t, t.return, s);
    }
    if (t === e) {
      N = null;
      break;
    }
    var o = t.sibling;
    if (o !== null) {
      o.return = t.return, N = o;
      break;
    }
    N = t.return;
  }
}
var xp = Math.ceil, Cl = vt.ReactCurrentDispatcher, uo = vt.ReactCurrentOwner, Ue = vt.ReactCurrentBatchConfig, U = 0, oe = null, ne = null, ae = 0, je = 0, gn = Mt(0), ie = 0, Er = null, Jt = 0, Al = 0, oo = 0, ir = null, Se = null, so = 0, Tn = 1 / 0, ot = null, Nl = !1, yu = null, Lt = null, Vr = !1, xt = null, jl = 0, ur = 0, gu = null, nl = -1, rl = 0;
function ye() {
  return U & 6 ? ee() : nl !== -1 ? nl : nl = ee();
}
function Tt(e) {
  return e.mode & 1 ? U & 2 && ae !== 0 ? ae & -ae : op.transition !== null ? (rl === 0 && (rl = La()), rl) : (e = $, e !== 0 || (e = window.event, e = e === void 0 ? 16 : Fa(e.type)), e) : 1;
}
function Xe(e, t, n, r) {
  if (50 < ur) throw ur = 0, gu = null, Error(w(185));
  Cr(e, n, r), (!(U & 2) || e !== oe) && (e === oe && (!(U & 2) && (Al |= n), ie === 4 && _t(e, ae)), xe(e, r), n === 1 && U === 0 && !(t.mode & 1) && (Tn = ee() + 500, Ml && Ft()));
}
function xe(e, t) {
  var n = e.callbackNode;
  od(e, t);
  var r = cl(e, e === oe ? ae : 0);
  if (r === 0) n !== null && Vo(n), e.callbackNode = null, e.callbackPriority = 0;
  else if (t = r & -r, e.callbackPriority !== t) {
    if (n != null && Vo(n), t === 1) e.tag === 0 ? up(Fs.bind(null, e)) : nc(Fs.bind(null, e)), np(function() {
      !(U & 6) && Ft();
    }), n = null;
    else {
      switch (Ta(r)) {
        case 1:
          n = Iu;
          break;
        case 4:
          n = Pa;
          break;
        case 16:
          n = al;
          break;
        case 536870912:
          n = za;
          break;
        default:
          n = al;
      }
      n = ef(n, Yc.bind(null, e));
    }
    e.callbackPriority = t, e.callbackNode = n;
  }
}
function Yc(e, t) {
  if (nl = -1, rl = 0, U & 6) throw Error(w(327));
  var n = e.callbackNode;
  if (xn() && e.callbackNode !== n) return null;
  var r = cl(e, e === oe ? ae : 0);
  if (r === 0) return null;
  if (r & 30 || r & e.expiredLanes || t) t = Pl(e, r);
  else {
    t = r;
    var l = U;
    U |= 2;
    var i = Xc();
    (oe !== e || ae !== t) && (ot = null, Tn = ee() + 500, Kt(e, t));
    do
      try {
        jp();
        break;
      } catch (o) {
        Gc(e, o);
      }
    while (!0);
    Yu(), Cl.current = i, U = l, ne !== null ? t = 0 : (oe = null, ae = 0, t = ie);
  }
  if (t !== 0) {
    if (t === 2 && (l = Vi(e), l !== 0 && (r = l, t = wu(e, l))), t === 1) throw n = Er, Kt(e, 0), _t(e, r), xe(e, ee()), n;
    if (t === 6) _t(e, r);
    else {
      if (l = e.current.alternate, !(r & 30) && !Cp(l) && (t = Pl(e, r), t === 2 && (i = Vi(e), i !== 0 && (r = i, t = wu(e, i))), t === 1)) throw n = Er, Kt(e, 0), _t(e, r), xe(e, ee()), n;
      switch (e.finishedWork = l, e.finishedLanes = r, t) {
        case 0:
        case 1:
          throw Error(w(345));
        case 2:
          Ht(e, Se, ot);
          break;
        case 3:
          if (_t(e, r), (r & 130023424) === r && (t = so + 500 - ee(), 10 < t)) {
            if (cl(e, 0) !== 0) break;
            if (l = e.suspendedLanes, (l & r) !== r) {
              ye(), e.pingedLanes |= e.suspendedLanes & l;
              break;
            }
            e.timeoutHandle = bi(Ht.bind(null, e, Se, ot), t);
            break;
          }
          Ht(e, Se, ot);
          break;
        case 4:
          if (_t(e, r), (r & 4194240) === r) break;
          for (t = e.eventTimes, l = -1; 0 < r; ) {
            var u = 31 - Ge(r);
            i = 1 << u, u = t[u], u > l && (l = u), r &= ~i;
          }
          if (r = l, r = ee() - r, r = (120 > r ? 120 : 480 > r ? 480 : 1080 > r ? 1080 : 1920 > r ? 1920 : 3e3 > r ? 3e3 : 4320 > r ? 4320 : 1960 * xp(r / 1960)) - r, 10 < r) {
            e.timeoutHandle = bi(Ht.bind(null, e, Se, ot), r);
            break;
          }
          Ht(e, Se, ot);
          break;
        case 5:
          Ht(e, Se, ot);
          break;
        default:
          throw Error(w(329));
      }
    }
  }
  return xe(e, ee()), e.callbackNode === n ? Yc.bind(null, e) : null;
}
function wu(e, t) {
  var n = ir;
  return e.current.memoizedState.isDehydrated && (Kt(e, t).flags |= 256), e = Pl(e, t), e !== 2 && (t = Se, Se = n, t !== null && Su(t)), e;
}
function Su(e) {
  Se === null ? Se = e : Se.push.apply(Se, e);
}
function Cp(e) {
  for (var t = e; ; ) {
    if (t.flags & 16384) {
      var n = t.updateQueue;
      if (n !== null && (n = n.stores, n !== null)) for (var r = 0; r < n.length; r++) {
        var l = n[r], i = l.getSnapshot;
        l = l.value;
        try {
          if (!Ze(i(), l)) return !1;
        } catch {
          return !1;
        }
      }
    }
    if (n = t.child, t.subtreeFlags & 16384 && n !== null) n.return = t, t = n;
    else {
      if (t === e) break;
      for (; t.sibling === null; ) {
        if (t.return === null || t.return === e) return !0;
        t = t.return;
      }
      t.sibling.return = t.return, t = t.sibling;
    }
  }
  return !0;
}
function _t(e, t) {
  for (t &= ~oo, t &= ~Al, e.suspendedLanes |= t, e.pingedLanes &= ~t, e = e.expirationTimes; 0 < t; ) {
    var n = 31 - Ge(t), r = 1 << n;
    e[n] = -1, t &= ~r;
  }
}
function Fs(e) {
  if (U & 6) throw Error(w(327));
  xn();
  var t = cl(e, 0);
  if (!(t & 1)) return xe(e, ee()), null;
  var n = Pl(e, t);
  if (e.tag !== 0 && n === 2) {
    var r = Vi(e);
    r !== 0 && (t = r, n = wu(e, r));
  }
  if (n === 1) throw n = Er, Kt(e, 0), _t(e, t), xe(e, ee()), n;
  if (n === 6) throw Error(w(345));
  return e.finishedWork = e.current.alternate, e.finishedLanes = t, Ht(e, Se, ot), xe(e, ee()), null;
}
function ao(e, t) {
  var n = U;
  U |= 1;
  try {
    return e(t);
  } finally {
    U = n, U === 0 && (Tn = ee() + 500, Ml && Ft());
  }
}
function qt(e) {
  xt !== null && xt.tag === 0 && !(U & 6) && xn();
  var t = U;
  U |= 1;
  var n = Ue.transition, r = $;
  try {
    if (Ue.transition = null, $ = 1, e) return e();
  } finally {
    $ = r, Ue.transition = n, U = t, !(U & 6) && Ft();
  }
}
function co() {
  je = gn.current, V(gn);
}
function Kt(e, t) {
  e.finishedWork = null, e.finishedLanes = 0;
  var n = e.timeoutHandle;
  if (n !== -1 && (e.timeoutHandle = -1, tp(n)), ne !== null) for (n = ne.return; n !== null; ) {
    var r = n;
    switch (Qu(r), r.tag) {
      case 1:
        r = r.type.childContextTypes, r != null && hl();
        break;
      case 3:
        zn(), V(_e), V(he), bu();
        break;
      case 5:
        qu(r);
        break;
      case 4:
        zn();
        break;
      case 13:
        V(Y);
        break;
      case 19:
        V(Y);
        break;
      case 10:
        Gu(r.type._context);
        break;
      case 22:
      case 23:
        co();
    }
    n = n.return;
  }
  if (oe = e, ne = e = Ot(e.current, null), ae = je = t, ie = 0, Er = null, oo = Al = Jt = 0, Se = ir = null, Qt !== null) {
    for (t = 0; t < Qt.length; t++) if (n = Qt[t], r = n.interleaved, r !== null) {
      n.interleaved = null;
      var l = r.next, i = n.pending;
      if (i !== null) {
        var u = i.next;
        i.next = l, r.next = u;
      }
      n.pending = r;
    }
    Qt = null;
  }
  return e;
}
function Gc(e, t) {
  do {
    var n = ne;
    try {
      if (Yu(), br.current = xl, El) {
        for (var r = G.memoizedState; r !== null; ) {
          var l = r.queue;
          l !== null && (l.pending = null), r = r.next;
        }
        El = !1;
      }
      if (Zt = 0, ue = le = G = null, rr = !1, Sr = 0, uo.current = null, n === null || n.return === null) {
        ie = 1, Er = t, ne = null;
        break;
      }
      e: {
        var i = e, u = n.return, o = n, s = t;
        if (t = ae, o.flags |= 32768, s !== null && typeof s == "object" && typeof s.then == "function") {
          var c = s, v = o, h = v.tag;
          if (!(v.mode & 1) && (h === 0 || h === 11 || h === 15)) {
            var m = v.alternate;
            m ? (v.updateQueue = m.updateQueue, v.memoizedState = m.memoizedState, v.lanes = m.lanes) : (v.updateQueue = null, v.memoizedState = null);
          }
          var S = xs(u);
          if (S !== null) {
            S.flags &= -257, Cs(S, u, o, i, t), S.mode & 1 && Es(i, c, t), t = S, s = c;
            var _ = t.updateQueue;
            if (_ === null) {
              var x = /* @__PURE__ */ new Set();
              x.add(s), t.updateQueue = x;
            } else _.add(s);
            break e;
          } else {
            if (!(t & 1)) {
              Es(i, c, t), fo();
              break e;
            }
            s = Error(w(426));
          }
        } else if (K && o.mode & 1) {
          var O = xs(u);
          if (O !== null) {
            !(O.flags & 65536) && (O.flags |= 256), Cs(O, u, o, i, t), Vu(Ln(s, o));
            break e;
          }
        }
        i = s = Ln(s, o), ie !== 4 && (ie = 2), ir === null ? ir = [i] : ir.push(i), i = u;
        do {
          switch (i.tag) {
            case 3:
              i.flags |= 65536, t &= -t, i.lanes |= t;
              var f = Tc(i, s, t);
              ys(i, f);
              break e;
            case 1:
              o = s;
              var a = i.type, d = i.stateNode;
              if (!(i.flags & 128) && (typeof a.getDerivedStateFromError == "function" || d !== null && typeof d.componentDidCatch == "function" && (Lt === null || !Lt.has(d)))) {
                i.flags |= 65536, t &= -t, i.lanes |= t;
                var g = Oc(i, o, t);
                ys(i, g);
                break e;
              }
          }
          i = i.return;
        } while (i !== null);
      }
      Jc(n);
    } catch (C) {
      t = C, ne === n && n !== null && (ne = n = n.return);
      continue;
    }
    break;
  } while (!0);
}
function Xc() {
  var e = Cl.current;
  return Cl.current = xl, e === null ? xl : e;
}
function fo() {
  (ie === 0 || ie === 3 || ie === 2) && (ie = 4), oe === null || !(Jt & 268435455) && !(Al & 268435455) || _t(oe, ae);
}
function Pl(e, t) {
  var n = U;
  U |= 2;
  var r = Xc();
  (oe !== e || ae !== t) && (ot = null, Kt(e, t));
  do
    try {
      Np();
      break;
    } catch (l) {
      Gc(e, l);
    }
  while (!0);
  if (Yu(), U = n, Cl.current = r, ne !== null) throw Error(w(261));
  return oe = null, ae = 0, ie;
}
function Np() {
  for (; ne !== null; ) Zc(ne);
}
function jp() {
  for (; ne !== null && !qf(); ) Zc(ne);
}
function Zc(e) {
  var t = bc(e.alternate, e, je);
  e.memoizedProps = e.pendingProps, t === null ? Jc(e) : ne = t, uo.current = null;
}
function Jc(e) {
  var t = e;
  do {
    var n = t.alternate;
    if (e = t.return, t.flags & 32768) {
      if (n = Sp(n, t), n !== null) {
        n.flags &= 32767, ne = n;
        return;
      }
      if (e !== null) e.flags |= 32768, e.subtreeFlags = 0, e.deletions = null;
      else {
        ie = 6, ne = null;
        return;
      }
    } else if (n = wp(n, t, je), n !== null) {
      ne = n;
      return;
    }
    if (t = t.sibling, t !== null) {
      ne = t;
      return;
    }
    ne = t = e;
  } while (t !== null);
  ie === 0 && (ie = 5);
}
function Ht(e, t, n) {
  var r = $, l = Ue.transition;
  try {
    Ue.transition = null, $ = 1, Pp(e, t, n, r);
  } finally {
    Ue.transition = l, $ = r;
  }
  return null;
}
function Pp(e, t, n, r) {
  do
    xn();
  while (xt !== null);
  if (U & 6) throw Error(w(327));
  n = e.finishedWork;
  var l = e.finishedLanes;
  if (n === null) return null;
  if (e.finishedWork = null, e.finishedLanes = 0, n === e.current) throw Error(w(177));
  e.callbackNode = null, e.callbackPriority = 0;
  var i = n.lanes | n.childLanes;
  if (sd(e, i), e === oe && (ne = oe = null, ae = 0), !(n.subtreeFlags & 2064) && !(n.flags & 2064) || Vr || (Vr = !0, ef(al, function() {
    return xn(), null;
  })), i = (n.flags & 15990) !== 0, n.subtreeFlags & 15990 || i) {
    i = Ue.transition, Ue.transition = null;
    var u = $;
    $ = 1;
    var o = U;
    U |= 4, uo.current = null, _p(e, n), Vc(n, e), Gd(Ji), fl = !!Zi, Ji = Zi = null, e.current = n, Ep(n), bf(), U = o, $ = u, Ue.transition = i;
  } else e.current = n;
  if (Vr && (Vr = !1, xt = e, jl = l), i = e.pendingLanes, i === 0 && (Lt = null), nd(n.stateNode), xe(e, ee()), t !== null) for (r = e.onRecoverableError, n = 0; n < t.length; n++) l = t[n], r(l.value, { componentStack: l.stack, digest: l.digest });
  if (Nl) throw Nl = !1, e = yu, yu = null, e;
  return jl & 1 && e.tag !== 0 && xn(), i = e.pendingLanes, i & 1 ? e === gu ? ur++ : (ur = 0, gu = e) : ur = 0, Ft(), null;
}
function xn() {
  if (xt !== null) {
    var e = Ta(jl), t = Ue.transition, n = $;
    try {
      if (Ue.transition = null, $ = 16 > e ? 16 : e, xt === null) var r = !1;
      else {
        if (e = xt, xt = null, jl = 0, U & 6) throw Error(w(331));
        var l = U;
        for (U |= 4, N = e.current; N !== null; ) {
          var i = N, u = i.child;
          if (N.flags & 16) {
            var o = i.deletions;
            if (o !== null) {
              for (var s = 0; s < o.length; s++) {
                var c = o[s];
                for (N = c; N !== null; ) {
                  var v = N;
                  switch (v.tag) {
                    case 0:
                    case 11:
                    case 15:
                      lr(8, v, i);
                  }
                  var h = v.child;
                  if (h !== null) h.return = v, N = h;
                  else for (; N !== null; ) {
                    v = N;
                    var m = v.sibling, S = v.return;
                    if (Hc(v), v === c) {
                      N = null;
                      break;
                    }
                    if (m !== null) {
                      m.return = S, N = m;
                      break;
                    }
                    N = S;
                  }
                }
              }
              var _ = i.alternate;
              if (_ !== null) {
                var x = _.child;
                if (x !== null) {
                  _.child = null;
                  do {
                    var O = x.sibling;
                    x.sibling = null, x = O;
                  } while (x !== null);
                }
              }
              N = i;
            }
          }
          if (i.subtreeFlags & 2064 && u !== null) u.return = i, N = u;
          else e: for (; N !== null; ) {
            if (i = N, i.flags & 2048) switch (i.tag) {
              case 0:
              case 11:
              case 15:
                lr(9, i, i.return);
            }
            var f = i.sibling;
            if (f !== null) {
              f.return = i.return, N = f;
              break e;
            }
            N = i.return;
          }
        }
        var a = e.current;
        for (N = a; N !== null; ) {
          u = N;
          var d = u.child;
          if (u.subtreeFlags & 2064 && d !== null) d.return = u, N = d;
          else e: for (u = a; N !== null; ) {
            if (o = N, o.flags & 2048) try {
              switch (o.tag) {
                case 0:
                case 11:
                case 15:
                  $l(9, o);
              }
            } catch (C) {
              q(o, o.return, C);
            }
            if (o === u) {
              N = null;
              break e;
            }
            var g = o.sibling;
            if (g !== null) {
              g.return = o.return, N = g;
              break e;
            }
            N = o.return;
          }
        }
        if (U = l, Ft(), tt && typeof tt.onPostCommitFiberRoot == "function") try {
          tt.onPostCommitFiberRoot(Tl, e);
        } catch {
        }
        r = !0;
      }
      return r;
    } finally {
      $ = n, Ue.transition = t;
    }
  }
  return !1;
}
function Us(e, t, n) {
  t = Ln(n, t), t = Tc(e, t, 1), e = zt(e, t, 1), t = ye(), e !== null && (Cr(e, 1, t), xe(e, t));
}
function q(e, t, n) {
  if (e.tag === 3) Us(e, e, n);
  else for (; t !== null; ) {
    if (t.tag === 3) {
      Us(t, e, n);
      break;
    } else if (t.tag === 1) {
      var r = t.stateNode;
      if (typeof t.type.getDerivedStateFromError == "function" || typeof r.componentDidCatch == "function" && (Lt === null || !Lt.has(r))) {
        e = Ln(n, e), e = Oc(t, e, 1), t = zt(t, e, 1), e = ye(), t !== null && (Cr(t, 1, e), xe(t, e));
        break;
      }
    }
    t = t.return;
  }
}
function zp(e, t, n) {
  var r = e.pingCache;
  r !== null && r.delete(t), t = ye(), e.pingedLanes |= e.suspendedLanes & n, oe === e && (ae & n) === n && (ie === 4 || ie === 3 && (ae & 130023424) === ae && 500 > ee() - so ? Kt(e, 0) : oo |= n), xe(e, t);
}
function qc(e, t) {
  t === 0 && (e.mode & 1 ? (t = Rr, Rr <<= 1, !(Rr & 130023424) && (Rr = 4194304)) : t = 1);
  var n = ye();
  e = mt(e, t), e !== null && (Cr(e, t, n), xe(e, n));
}
function Lp(e) {
  var t = e.memoizedState, n = 0;
  t !== null && (n = t.retryLane), qc(e, n);
}
function Tp(e, t) {
  var n = 0;
  switch (e.tag) {
    case 13:
      var r = e.stateNode, l = e.memoizedState;
      l !== null && (n = l.retryLane);
      break;
    case 19:
      r = e.stateNode;
      break;
    default:
      throw Error(w(314));
  }
  r !== null && r.delete(t), qc(e, n);
}
var bc;
bc = function(e, t, n) {
  if (e !== null) if (e.memoizedProps !== t.pendingProps || _e.current) ke = !0;
  else {
    if (!(e.lanes & n) && !(t.flags & 128)) return ke = !1, gp(e, t, n);
    ke = !!(e.flags & 131072);
  }
  else ke = !1, K && t.flags & 1048576 && rc(t, gl, t.index);
  switch (t.lanes = 0, t.tag) {
    case 2:
      var r = t.type;
      tl(e, t), e = t.pendingProps;
      var l = Nn(t, he.current);
      En(t, n), l = to(null, t, r, e, l, n);
      var i = no();
      return t.flags |= 1, typeof l == "object" && l !== null && typeof l.render == "function" && l.$$typeof === void 0 ? (t.tag = 1, t.memoizedState = null, t.updateQueue = null, Ee(r) ? (i = !0, vl(t)) : i = !1, t.memoizedState = l.state !== null && l.state !== void 0 ? l.state : null, Zu(t), l.updater = Ul, t.stateNode = l, l._reactInternals = t, uu(t, r, e, n), t = au(null, t, r, !0, i, n)) : (t.tag = 0, K && i && Wu(t), ve(null, t, l, n), t = t.child), t;
    case 16:
      r = t.elementType;
      e: {
        switch (tl(e, t), e = t.pendingProps, l = r._init, r = l(r._payload), t.type = r, l = t.tag = Dp(r), e = Ve(r, e), l) {
          case 0:
            t = su(null, t, r, e, n);
            break e;
          case 1:
            t = Ps(null, t, r, e, n);
            break e;
          case 11:
            t = Ns(null, t, r, e, n);
            break e;
          case 14:
            t = js(null, t, r, Ve(r.type, e), n);
            break e;
        }
        throw Error(w(
          306,
          r,
          ""
        ));
      }
      return t;
    case 0:
      return r = t.type, l = t.pendingProps, l = t.elementType === r ? l : Ve(r, l), su(e, t, r, l, n);
    case 1:
      return r = t.type, l = t.pendingProps, l = t.elementType === r ? l : Ve(r, l), Ps(e, t, r, l, n);
    case 3:
      e: {
        if (Mc(t), e === null) throw Error(w(387));
        r = t.pendingProps, i = t.memoizedState, l = i.element, ac(e, t), kl(t, r, null, n);
        var u = t.memoizedState;
        if (r = u.element, i.isDehydrated) if (i = { element: r, isDehydrated: !1, cache: u.cache, pendingSuspenseBoundaries: u.pendingSuspenseBoundaries, transitions: u.transitions }, t.updateQueue.baseState = i, t.memoizedState = i, t.flags & 256) {
          l = Ln(Error(w(423)), t), t = zs(e, t, r, n, l);
          break e;
        } else if (r !== l) {
          l = Ln(Error(w(424)), t), t = zs(e, t, r, n, l);
          break e;
        } else for (Pe = Pt(t.stateNode.containerInfo.firstChild), ze = t, K = !0, Ye = null, n = oc(t, null, r, n), t.child = n; n; ) n.flags = n.flags & -3 | 4096, n = n.sibling;
        else {
          if (jn(), r === l) {
            t = ht(e, t, n);
            break e;
          }
          ve(e, t, r, n);
        }
        t = t.child;
      }
      return t;
    case 5:
      return cc(t), e === null && ru(t), r = t.type, l = t.pendingProps, i = e !== null ? e.memoizedProps : null, u = l.children, qi(r, l) ? u = null : i !== null && qi(r, i) && (t.flags |= 32), Rc(e, t), ve(e, t, u, n), t.child;
    case 6:
      return e === null && ru(t), null;
    case 13:
      return Fc(e, t, n);
    case 4:
      return Ju(t, t.stateNode.containerInfo), r = t.pendingProps, e === null ? t.child = Pn(t, null, r, n) : ve(e, t, r, n), t.child;
    case 11:
      return r = t.type, l = t.pendingProps, l = t.elementType === r ? l : Ve(r, l), Ns(e, t, r, l, n);
    case 7:
      return ve(e, t, t.pendingProps, n), t.child;
    case 8:
      return ve(e, t, t.pendingProps.children, n), t.child;
    case 12:
      return ve(e, t, t.pendingProps.children, n), t.child;
    case 10:
      e: {
        if (r = t.type._context, l = t.pendingProps, i = t.memoizedProps, u = l.value, H(wl, r._currentValue), r._currentValue = u, i !== null) if (Ze(i.value, u)) {
          if (i.children === l.children && !_e.current) {
            t = ht(e, t, n);
            break e;
          }
        } else for (i = t.child, i !== null && (i.return = t); i !== null; ) {
          var o = i.dependencies;
          if (o !== null) {
            u = i.child;
            for (var s = o.firstContext; s !== null; ) {
              if (s.context === r) {
                if (i.tag === 1) {
                  s = ft(-1, n & -n), s.tag = 2;
                  var c = i.updateQueue;
                  if (c !== null) {
                    c = c.shared;
                    var v = c.pending;
                    v === null ? s.next = s : (s.next = v.next, v.next = s), c.pending = s;
                  }
                }
                i.lanes |= n, s = i.alternate, s !== null && (s.lanes |= n), lu(
                  i.return,
                  n,
                  t
                ), o.lanes |= n;
                break;
              }
              s = s.next;
            }
          } else if (i.tag === 10) u = i.type === t.type ? null : i.child;
          else if (i.tag === 18) {
            if (u = i.return, u === null) throw Error(w(341));
            u.lanes |= n, o = u.alternate, o !== null && (o.lanes |= n), lu(u, n, t), u = i.sibling;
          } else u = i.child;
          if (u !== null) u.return = i;
          else for (u = i; u !== null; ) {
            if (u === t) {
              u = null;
              break;
            }
            if (i = u.sibling, i !== null) {
              i.return = u.return, u = i;
              break;
            }
            u = u.return;
          }
          i = u;
        }
        ve(e, t, l.children, n), t = t.child;
      }
      return t;
    case 9:
      return l = t.type, r = t.pendingProps.children, En(t, n), l = $e(l), r = r(l), t.flags |= 1, ve(e, t, r, n), t.child;
    case 14:
      return r = t.type, l = Ve(r, t.pendingProps), l = Ve(r.type, l), js(e, t, r, l, n);
    case 15:
      return Dc(e, t, t.type, t.pendingProps, n);
    case 17:
      return r = t.type, l = t.pendingProps, l = t.elementType === r ? l : Ve(r, l), tl(e, t), t.tag = 1, Ee(r) ? (e = !0, vl(t)) : e = !1, En(t, n), Lc(t, r, l), uu(t, r, l, n), au(null, t, r, !0, e, n);
    case 19:
      return Uc(e, t, n);
    case 22:
      return Ic(e, t, n);
  }
  throw Error(w(156, t.tag));
};
function ef(e, t) {
  return ja(e, t);
}
function Op(e, t, n, r) {
  this.tag = e, this.key = n, this.sibling = this.child = this.return = this.stateNode = this.type = this.elementType = null, this.index = 0, this.ref = null, this.pendingProps = t, this.dependencies = this.memoizedState = this.updateQueue = this.memoizedProps = null, this.mode = r, this.subtreeFlags = this.flags = 0, this.deletions = null, this.childLanes = this.lanes = 0, this.alternate = null;
}
function Fe(e, t, n, r) {
  return new Op(e, t, n, r);
}
function po(e) {
  return e = e.prototype, !(!e || !e.isReactComponent);
}
function Dp(e) {
  if (typeof e == "function") return po(e) ? 1 : 0;
  if (e != null) {
    if (e = e.$$typeof, e === Tu) return 11;
    if (e === Ou) return 14;
  }
  return 2;
}
function Ot(e, t) {
  var n = e.alternate;
  return n === null ? (n = Fe(e.tag, t, e.key, e.mode), n.elementType = e.elementType, n.type = e.type, n.stateNode = e.stateNode, n.alternate = e, e.alternate = n) : (n.pendingProps = t, n.type = e.type, n.flags = 0, n.subtreeFlags = 0, n.deletions = null), n.flags = e.flags & 14680064, n.childLanes = e.childLanes, n.lanes = e.lanes, n.child = e.child, n.memoizedProps = e.memoizedProps, n.memoizedState = e.memoizedState, n.updateQueue = e.updateQueue, t = e.dependencies, n.dependencies = t === null ? null : { lanes: t.lanes, firstContext: t.firstContext }, n.sibling = e.sibling, n.index = e.index, n.ref = e.ref, n;
}
function ll(e, t, n, r, l, i) {
  var u = 2;
  if (r = e, typeof e == "function") po(e) && (u = 1);
  else if (typeof e == "string") u = 5;
  else e: switch (e) {
    case sn:
      return Yt(n.children, l, i, t);
    case Lu:
      u = 8, l |= 8;
      break;
    case Li:
      return e = Fe(12, n, t, l | 2), e.elementType = Li, e.lanes = i, e;
    case Ti:
      return e = Fe(13, n, t, l), e.elementType = Ti, e.lanes = i, e;
    case Oi:
      return e = Fe(19, n, t, l), e.elementType = Oi, e.lanes = i, e;
    case ca:
      return Bl(n, l, i, t);
    default:
      if (typeof e == "object" && e !== null) switch (e.$$typeof) {
        case sa:
          u = 10;
          break e;
        case aa:
          u = 9;
          break e;
        case Tu:
          u = 11;
          break e;
        case Ou:
          u = 14;
          break e;
        case wt:
          u = 16, r = null;
          break e;
      }
      throw Error(w(130, e == null ? e : typeof e, ""));
  }
  return t = Fe(u, n, t, l), t.elementType = e, t.type = r, t.lanes = i, t;
}
function Yt(e, t, n, r) {
  return e = Fe(7, e, r, t), e.lanes = n, e;
}
function Bl(e, t, n, r) {
  return e = Fe(22, e, r, t), e.elementType = ca, e.lanes = n, e.stateNode = { isHidden: !1 }, e;
}
function Ei(e, t, n) {
  return e = Fe(6, e, null, t), e.lanes = n, e;
}
function xi(e, t, n) {
  return t = Fe(4, e.children !== null ? e.children : [], e.key, t), t.lanes = n, t.stateNode = { containerInfo: e.containerInfo, pendingChildren: null, implementation: e.implementation }, t;
}
function Ip(e, t, n, r, l) {
  this.tag = t, this.containerInfo = e, this.finishedWork = this.pingCache = this.current = this.pendingChildren = null, this.timeoutHandle = -1, this.callbackNode = this.pendingContext = this.context = null, this.callbackPriority = 0, this.eventTimes = li(0), this.expirationTimes = li(-1), this.entangledLanes = this.finishedLanes = this.mutableReadLanes = this.expiredLanes = this.pingedLanes = this.suspendedLanes = this.pendingLanes = 0, this.entanglements = li(0), this.identifierPrefix = r, this.onRecoverableError = l, this.mutableSourceEagerHydrationData = null;
}
function mo(e, t, n, r, l, i, u, o, s) {
  return e = new Ip(e, t, n, o, s), t === 1 ? (t = 1, i === !0 && (t |= 8)) : t = 0, i = Fe(3, null, null, t), e.current = i, i.stateNode = e, i.memoizedState = { element: r, isDehydrated: n, cache: null, transitions: null, pendingSuspenseBoundaries: null }, Zu(i), e;
}
function Rp(e, t, n) {
  var r = 3 < arguments.length && arguments[3] !== void 0 ? arguments[3] : null;
  return { $$typeof: on, key: r == null ? null : "" + r, children: e, containerInfo: t, implementation: n };
}
function tf(e) {
  if (!e) return It;
  e = e._reactInternals;
  e: {
    if (en(e) !== e || e.tag !== 1) throw Error(w(170));
    var t = e;
    do {
      switch (t.tag) {
        case 3:
          t = t.stateNode.context;
          break e;
        case 1:
          if (Ee(t.type)) {
            t = t.stateNode.__reactInternalMemoizedMergedChildContext;
            break e;
          }
      }
      t = t.return;
    } while (t !== null);
    throw Error(w(171));
  }
  if (e.tag === 1) {
    var n = e.type;
    if (Ee(n)) return tc(e, n, t);
  }
  return t;
}
function nf(e, t, n, r, l, i, u, o, s) {
  return e = mo(n, r, !0, e, l, i, u, o, s), e.context = tf(null), n = e.current, r = ye(), l = Tt(n), i = ft(r, l), i.callback = t ?? null, zt(n, i, l), e.current.lanes = l, Cr(e, l, r), xe(e, r), e;
}
function Hl(e, t, n, r) {
  var l = t.current, i = ye(), u = Tt(l);
  return n = tf(n), t.context === null ? t.context = n : t.pendingContext = n, t = ft(i, u), t.payload = { element: e }, r = r === void 0 ? null : r, r !== null && (t.callback = r), e = zt(l, t, u), e !== null && (Xe(e, l, u, i), qr(e, l, u)), u;
}
function zl(e) {
  if (e = e.current, !e.child) return null;
  switch (e.child.tag) {
    case 5:
      return e.child.stateNode;
    default:
      return e.child.stateNode;
  }
}
function $s(e, t) {
  if (e = e.memoizedState, e !== null && e.dehydrated !== null) {
    var n = e.retryLane;
    e.retryLane = n !== 0 && n < t ? n : t;
  }
}
function ho(e, t) {
  $s(e, t), (e = e.alternate) && $s(e, t);
}
function Mp() {
  return null;
}
var rf = typeof reportError == "function" ? reportError : function(e) {
  console.error(e);
};
function vo(e) {
  this._internalRoot = e;
}
Wl.prototype.render = vo.prototype.render = function(e) {
  var t = this._internalRoot;
  if (t === null) throw Error(w(409));
  Hl(e, t, null, null);
};
Wl.prototype.unmount = vo.prototype.unmount = function() {
  var e = this._internalRoot;
  if (e !== null) {
    this._internalRoot = null;
    var t = e.containerInfo;
    qt(function() {
      Hl(null, e, null, null);
    }), t[pt] = null;
  }
};
function Wl(e) {
  this._internalRoot = e;
}
Wl.prototype.unstable_scheduleHydration = function(e) {
  if (e) {
    var t = Ia();
    e = { blockedOn: null, target: e, priority: t };
    for (var n = 0; n < kt.length && t !== 0 && t < kt[n].priority; n++) ;
    kt.splice(n, 0, e), n === 0 && Ma(e);
  }
};
function yo(e) {
  return !(!e || e.nodeType !== 1 && e.nodeType !== 9 && e.nodeType !== 11);
}
function Ql(e) {
  return !(!e || e.nodeType !== 1 && e.nodeType !== 9 && e.nodeType !== 11 && (e.nodeType !== 8 || e.nodeValue !== " react-mount-point-unstable "));
}
function As() {
}
function Fp(e, t, n, r, l) {
  if (l) {
    if (typeof r == "function") {
      var i = r;
      r = function() {
        var c = zl(u);
        i.call(c);
      };
    }
    var u = nf(t, r, e, 0, null, !1, !1, "", As);
    return e._reactRootContainer = u, e[pt] = u.current, hr(e.nodeType === 8 ? e.parentNode : e), qt(), u;
  }
  for (; l = e.lastChild; ) e.removeChild(l);
  if (typeof r == "function") {
    var o = r;
    r = function() {
      var c = zl(s);
      o.call(c);
    };
  }
  var s = mo(e, 0, !1, null, null, !1, !1, "", As);
  return e._reactRootContainer = s, e[pt] = s.current, hr(e.nodeType === 8 ? e.parentNode : e), qt(function() {
    Hl(t, s, n, r);
  }), s;
}
function Vl(e, t, n, r, l) {
  var i = n._reactRootContainer;
  if (i) {
    var u = i;
    if (typeof l == "function") {
      var o = l;
      l = function() {
        var s = zl(u);
        o.call(s);
      };
    }
    Hl(t, u, e, l);
  } else u = Fp(n, t, e, l, r);
  return zl(u);
}
Oa = function(e) {
  switch (e.tag) {
    case 3:
      var t = e.stateNode;
      if (t.current.memoizedState.isDehydrated) {
        var n = Zn(t.pendingLanes);
        n !== 0 && (Ru(t, n | 1), xe(t, ee()), !(U & 6) && (Tn = ee() + 500, Ft()));
      }
      break;
    case 13:
      qt(function() {
        var r = mt(e, 1);
        if (r !== null) {
          var l = ye();
          Xe(r, e, 1, l);
        }
      }), ho(e, 1);
  }
};
Mu = function(e) {
  if (e.tag === 13) {
    var t = mt(e, 134217728);
    if (t !== null) {
      var n = ye();
      Xe(t, e, 134217728, n);
    }
    ho(e, 134217728);
  }
};
Da = function(e) {
  if (e.tag === 13) {
    var t = Tt(e), n = mt(e, t);
    if (n !== null) {
      var r = ye();
      Xe(n, e, t, r);
    }
    ho(e, t);
  }
};
Ia = function() {
  return $;
};
Ra = function(e, t) {
  var n = $;
  try {
    return $ = e, t();
  } finally {
    $ = n;
  }
};
Hi = function(e, t, n) {
  switch (t) {
    case "input":
      if (Ri(e, n), t = n.name, n.type === "radio" && t != null) {
        for (n = e; n.parentNode; ) n = n.parentNode;
        for (n = n.querySelectorAll("input[name=" + JSON.stringify("" + t) + '][type="radio"]'), t = 0; t < n.length; t++) {
          var r = n[t];
          if (r !== e && r.form === e.form) {
            var l = Rl(r);
            if (!l) throw Error(w(90));
            da(r), Ri(r, l);
          }
        }
      }
      break;
    case "textarea":
      ma(e, n);
      break;
    case "select":
      t = n.value, t != null && wn(e, !!n.multiple, t, !1);
  }
};
ka = ao;
_a = qt;
var Up = { usingClientEntryPoint: !1, Events: [jr, dn, Rl, wa, Sa, ao] }, Yn = { findFiberByHostInstance: Wt, bundleType: 0, version: "18.3.1", rendererPackageName: "react-dom" }, $p = { bundleType: Yn.bundleType, version: Yn.version, rendererPackageName: Yn.rendererPackageName, rendererConfig: Yn.rendererConfig, overrideHookState: null, overrideHookStateDeletePath: null, overrideHookStateRenamePath: null, overrideProps: null, overridePropsDeletePath: null, overridePropsRenamePath: null, setErrorHandler: null, setSuspenseHandler: null, scheduleUpdate: null, currentDispatcherRef: vt.ReactCurrentDispatcher, findHostInstanceByFiber: function(e) {
  return e = Ca(e), e === null ? null : e.stateNode;
}, findFiberByHostInstance: Yn.findFiberByHostInstance || Mp, findHostInstancesForRefresh: null, scheduleRefresh: null, scheduleRoot: null, setRefreshHandler: null, getCurrentFiber: null, reconcilerVersion: "18.3.1-next-f1338f8080-20240426" };
if (typeof __REACT_DEVTOOLS_GLOBAL_HOOK__ < "u") {
  var Kr = __REACT_DEVTOOLS_GLOBAL_HOOK__;
  if (!Kr.isDisabled && Kr.supportsFiber) try {
    Tl = Kr.inject($p), tt = Kr;
  } catch {
  }
}
Te.__SECRET_INTERNALS_DO_NOT_USE_OR_YOU_WILL_BE_FIRED = Up;
Te.createPortal = function(e, t) {
  var n = 2 < arguments.length && arguments[2] !== void 0 ? arguments[2] : null;
  if (!yo(t)) throw Error(w(200));
  return Rp(e, t, null, n);
};
Te.createRoot = function(e, t) {
  if (!yo(e)) throw Error(w(299));
  var n = !1, r = "", l = rf;
  return t != null && (t.unstable_strictMode === !0 && (n = !0), t.identifierPrefix !== void 0 && (r = t.identifierPrefix), t.onRecoverableError !== void 0 && (l = t.onRecoverableError)), t = mo(e, 1, !1, null, null, n, !1, r, l), e[pt] = t.current, hr(e.nodeType === 8 ? e.parentNode : e), new vo(t);
};
Te.findDOMNode = function(e) {
  if (e == null) return null;
  if (e.nodeType === 1) return e;
  var t = e._reactInternals;
  if (t === void 0)
    throw typeof e.render == "function" ? Error(w(188)) : (e = Object.keys(e).join(","), Error(w(268, e)));
  return e = Ca(t), e = e === null ? null : e.stateNode, e;
};
Te.flushSync = function(e) {
  return qt(e);
};
Te.hydrate = function(e, t, n) {
  if (!Ql(t)) throw Error(w(200));
  return Vl(null, e, t, !0, n);
};
Te.hydrateRoot = function(e, t, n) {
  if (!yo(e)) throw Error(w(405));
  var r = n != null && n.hydratedSources || null, l = !1, i = "", u = rf;
  if (n != null && (n.unstable_strictMode === !0 && (l = !0), n.identifierPrefix !== void 0 && (i = n.identifierPrefix), n.onRecoverableError !== void 0 && (u = n.onRecoverableError)), t = nf(t, null, e, 1, n ?? null, l, !1, i, u), e[pt] = t.current, hr(e), r) for (e = 0; e < r.length; e++) n = r[e], l = n._getVersion, l = l(n._source), t.mutableSourceEagerHydrationData == null ? t.mutableSourceEagerHydrationData = [n, l] : t.mutableSourceEagerHydrationData.push(
    n,
    l
  );
  return new Wl(t);
};
Te.render = function(e, t, n) {
  if (!Ql(t)) throw Error(w(200));
  return Vl(null, e, t, !1, n);
};
Te.unmountComponentAtNode = function(e) {
  if (!Ql(e)) throw Error(w(40));
  return e._reactRootContainer ? (qt(function() {
    Vl(null, null, e, !1, function() {
      e._reactRootContainer = null, e[pt] = null;
    });
  }), !0) : !1;
};
Te.unstable_batchedUpdates = ao;
Te.unstable_renderSubtreeIntoContainer = function(e, t, n, r) {
  if (!Ql(n)) throw Error(w(200));
  if (e == null || e._reactInternals === void 0) throw Error(w(38));
  return Vl(e, t, n, !1, r);
};
Te.version = "18.3.1-next-f1338f8080-20240426";
function lf() {
  if (!(typeof __REACT_DEVTOOLS_GLOBAL_HOOK__ > "u" || typeof __REACT_DEVTOOLS_GLOBAL_HOOK__.checkDCE != "function"))
    try {
      __REACT_DEVTOOLS_GLOBAL_HOOK__.checkDCE(lf);
    } catch (e) {
      console.error(e);
    }
}
lf(), la.exports = Te;
var Ap = la.exports, uf, Bs = Ap;
uf = Bs.createRoot, Bs.hydrateRoot;
function Bp({ title: e, onClose: t, children: n }) {
  const r = R.useRef(null), l = R.useRef(t);
  return l.current = t, R.useEffect(() => {
    var s;
    const i = document.activeElement, u = r.current;
    (s = u == null ? void 0 : u.querySelector("button")) == null || s.focus();
    const o = (c) => {
      const v = c.target instanceof Element ? c.target.closest(".modal") : null;
      if (v && v !== (u == null ? void 0 : u.parentElement) || document.querySelector(".modal:not(.asset-modal-mask)")) return;
      if (c.key === "Escape") {
        c.preventDefault(), l.current();
        return;
      }
      if (c.key !== "Tab" || !u) return;
      const h = [...u.querySelectorAll('button:not(:disabled),input:not(:disabled),select:not(:disabled),[tabindex="0"]')];
      h.length && (c.shiftKey && document.activeElement === h[0] && (c.preventDefault(), h[h.length - 1].focus()), !c.shiftKey && document.activeElement === h[h.length - 1] && (c.preventDefault(), h[0].focus()));
    };
    return document.addEventListener("keydown", o), () => {
      document.removeEventListener("keydown", o), i == null || i.focus();
    };
  }, []), /* @__PURE__ */ p.jsx("div", { className: "modal asset-modal-mask", onClick: t, children: /* @__PURE__ */ p.jsxs("section", { ref: r, className: "asset-modal", role: "dialog", "aria-modal": "true", "aria-label": e, onClick: (i) => i.stopPropagation(), children: [
    /* @__PURE__ */ p.jsxs("div", { className: "asset-modal-header", children: [
      /* @__PURE__ */ p.jsx("h3", { children: e }),
      /* @__PURE__ */ p.jsx("button", { className: "btn sm", onClick: t, children: "关闭" })
    ] }),
    n
  ] }) });
}
let of;
const Ci = () => of, sf = () => localStorage.getItem("dsh_token") || "";
function Hp(e) {
  const t = e.account_id || e.id;
  if (!t || !e.tenant_id) throw Error("当前 FDE 会话身份未确认。");
  of = { id: t, tenant_id: e.tenant_id };
}
function Wp({ description: e, explanation: t }) {
  var l;
  const n = (i) => (i == null ? void 0 : i.trim()) || "尚未提供说明", r = [["解决什么问题", n((t == null ? void 0 : t.problem) || e)], ["输入", n(t == null ? void 0 : t.input)], ["输出", n(t == null ? void 0 : t.output)], ["依赖与触发", n(t == null ? void 0 : t.dependencies)], ["是否调用模型", n(t == null ? void 0 : t.model_usage)], ["不能做什么", n(t == null ? void 0 : t.limits)]];
  return /* @__PURE__ */ p.jsxs("article", { className: "pg-panel", "aria-label": "插件工作说明", children: [
    /* @__PURE__ */ p.jsx("h4", { children: "插件工作说明" }),
    /* @__PURE__ */ p.jsxs("dl", { className: "pg-explanation", children: [
      r.slice(0, 2).map(([i, u]) => /* @__PURE__ */ p.jsxs("div", { children: [
        /* @__PURE__ */ p.jsx("dt", { children: i }),
        /* @__PURE__ */ p.jsx("dd", { children: u })
      ] }, i)),
      /* @__PURE__ */ p.jsxs("div", { children: [
        /* @__PURE__ */ p.jsx("dt", { children: "核心处理步骤" }),
        /* @__PURE__ */ p.jsx("dd", { children: (l = t == null ? void 0 : t.steps) != null && l.length ? /* @__PURE__ */ p.jsx("ol", { children: t.steps.map((i, u) => /* @__PURE__ */ p.jsx("li", { children: i }, u)) }) : "尚未提供说明" })
      ] }),
      r.slice(2).map(([i, u]) => /* @__PURE__ */ p.jsxs("div", { children: [
        /* @__PURE__ */ p.jsx("dt", { children: i }),
        /* @__PURE__ */ p.jsx("dd", { children: u })
      ] }, i))
    ] }),
    (t == null ? void 0 : t.source) && /* @__PURE__ */ p.jsxs("p", { className: "muted", children: [
      "说明来源：",
      t.source
    ] })
  ] });
}
const Kl = (e) => "dsh:cordis-pending:" + e, il = (e) => {
  try {
    const t = JSON.parse(localStorage.getItem(Kl(e)) || "null");
    if (t && ["previewId", "operation", "runtimeId", "revision", "submittedAt"].every((n) => typeof t[n] == "string")) return t;
  } catch {
  }
}, Qp = (e, t) => {
  try {
    return localStorage.setItem(Kl(e), JSON.stringify(t)), !0;
  } catch {
    return !1;
  }
}, Vp = (e, t) => {
  var n;
  if (((n = il(e)) == null ? void 0 : n.previewId) === t)
    try {
      localStorage.removeItem(Kl(e));
    } catch {
    }
}, Ni = "/api/v1/platform-governance", Kp = { PENDING: "等待依赖", LOADING: "加载中", ACTIVE: "已加载", FAILED: "失败", UNLOADING: "卸载中", DISPOSED: "已卸载" }, ku = [["native_core", "原生核心"], ["platform_security", "平台接入与安全"], ["public_capability", "公共能力"], ["professional_business", "专业业务"], ["development_operations", "开发运维"], ["unclassified", "未分类"]], Hs = { enable: "启用", disable: "停用", reload: "更新并重载", retire: "退役", restore: "恢复退役", create: "新建分组", move: "移动", isolate: "调整隔离", remove: "移除分组", catalog: "接入新声明" }, Yp = (e) => {
  var t, n;
  return e.retired !== !0 && (!e.desired_enabled || !e.effective_enabled || e.observation.status !== "fresh" || ["FAILED", "PENDING", "DISPOSED"].includes(((t = e.instance) == null ? void 0 : t.state) || "") || ((n = e.availability) == null ? void 0 : n.status) === "unavailable");
}, Ws = (e) => {
  var t;
  return ((t = e.label) == null ? void 0 : t.trim()) || "未提供可信名称";
}, _u = (e) => ku.some(([t]) => t !== "unclassified" && t === e.technical_layer) ? e.technical_layer : "unclassified";
function af(e, t) {
  return (e == null ? void 0 : e.status) === "fresh" && t ? Kp[t.state] || "运行状态未识别" : { no_instance: "尚未创建实例", stale: "观测已过期", disconnected: "实例失联" }[(e == null ? void 0 : e.status) || ""] || "尚未取得运行状态";
}
function Qs(e) {
  return af(e.observation, e.instance);
}
function Gp(e, t, n, r = !1) {
  var s;
  const l = n.trim().toLocaleLowerCase(), i = new Map(e.map((c) => [c.entry_id, c])), u = new Set(e.filter((c) => (!r || Yp(c)) && (t === "all" || _u(c) === t) && (!l || [c.label, c.technical_label, c.module_name, c.entry_id, c.registration_id].filter(Boolean).join(" ").toLocaleLowerCase().includes(l))).map((c) => c.entry_id)), o = new Set(u);
  for (const c of u) {
    let v = (s = i.get(c)) == null ? void 0 : s.parent_id;
    const h = /* @__PURE__ */ new Set([c]);
    for (; v && !h.has(v); ) {
      h.add(v);
      const m = i.get(v);
      if (!m) break;
      o.add(v), v = m.parent_id;
    }
  }
  return { nodes: e.filter((c) => o.has(c.entry_id)), matches: u };
}
const Vs = (e) => {
  var t, n, r;
  return e.observation.status !== "fresh" ? "muted" : ((t = e.instance) == null ? void 0 : t.state) === "ACTIVE" ? "ready" : ((n = e.instance) == null ? void 0 : n.state) === "FAILED" ? "failed" : ["PENDING", "LOADING", "UNLOADING"].includes(((r = e.instance) == null ? void 0 : r.state) || "") ? "pending" : "muted";
}, Xp = (e) => e.retired ? "插件已标记退役，保留配置与历史；实际实例状态以上方读回为准，恢复后仍停用。" : e.observation.status === "no_instance" ? e.desired_enabled ? e.effective_enabled ? "当前未创建实例，需核对依赖与启动记录。" : "当前装配未生效，可能由上层分组停用；请核对真实装配树。" : "目标配置已停用，当前未创建实例。" : e.observation.status === "stale" ? "已有观测已过期，请刷新后核对当前状态。" : e.observation.status === "disconnected" ? "当前无法连接运行实例，请恢复连接后刷新。" : "尚未取得此条目的运行状态，请刷新或查看技术原因。", Zp = (e) => ({ official_profile_read_only: "官方原生装配，此页只读；产品配置不修改其启停。", product_root_protected: "产品装配根受保护；请在所属子条目预览调整。" })[e] || "此装配条目由提供方保护，当前页面只读；技术原因见下方详情。", un = (e) => typeof e == "string" ? e : JSON.stringify(e) ?? "—", Jp = (e) => e instanceof Error ? e.message : String(e), ji = (e) => {
  const t = Jp(e), n = e == null ? void 0 : e.status;
  if (n === 401 || n === 403) return t;
  const r = {
    catalog_revision_conflict: "当前声明目录已变化，请核对最新摘要并重新预览。",
    approved_manifest_catalog_invalid: "目标声明目录不存在或校验失败，请核对已准备的目录与摘要。",
    catalog_unchanged: "声明目录没有变化，无需接入。",
    catalog_preview_capacity: "未结束的声明预览已达上限，请等待已有预览失效。",
    trusted_catalog_binding_required: "当前实例未绑定可接入的声明目录，请核对实例配置。",
    plugin_retired: "该条目已退役，请先恢复退役；恢复后保持停用。",
    plugin_not_retired: "该条目未退役，请刷新后核对。",
    retirement_requires_plugin_entry: "仅插件条目支持退役，分组不适用。",
    disabled_entry_cannot_reload: "该条目或所属分组已停用，请先启用，再预览更新并重载。",
    reload_candidate_invalid: "无法准备兼容更新包，请检查插件代码、界面文件和声明是否匹配；声明变更需走受控目录更新。",
    configuration_revision_conflict: "配置已发生变化，请刷新运行状态后重新预览。",
    runtime_changed_since_preview: "运行实例已变化，请刷新运行状态后重新预览。",
    preview_missing_or_expired: "操作预览已失效，请重新预览并确认。"
  };
  return r[t] ? r[t] : t.includes("cordis_runtime_unavailable") || t.includes("Cordis运行时未连接") ? "Cordis 运行时未连接，请检查实例后刷新。" : t;
};
function qp({ request: e, initialRegistrationId: t, initialView: n, onViewChange: r, onBack: l, backLabel: i = "返回原插件详情", productIds: u = [], onOpenPlugin: o, onOpenNetwork: s }) {
  var Eo, xo, Co, No, jo, Po, zo, Lo, To, Oo;
  const [c, v] = R.useState(null), [h, m] = R.useState(""), [S, _] = R.useState((n == null ? void 0 : n.entryId) ?? null), [x, O] = R.useState(null), [f, a] = R.useState(""), [d, g] = R.useState(""), [C, j] = R.useState(""), [P, z] = R.useState(""), [Z, F] = R.useState(""), [re, De] = R.useState(!1), [Ut, Ce] = R.useState(""), [Yl, rt] = R.useState(""), [tn, E] = R.useState(""), [L, T] = R.useState(0), [A, J] = R.useState((n == null ? void 0 : n.layer) ?? "all"), [Be, He] = R.useState((n == null ? void 0 : n.query) ?? ""), [lt, We] = R.useState((n == null ? void 0 : n.attention) ?? !1), [Rn, bp] = R.useState(""), [em, tm] = R.useState(""), [nm, rm] = R.useState("changed_workspace"), go = () => {
    var y, I;
    return `${((y = Ci()) == null ? void 0 : y.tenant_id) || ""}:${((I = Ci()) == null ? void 0 : I.id) || ""}:${sf()}`;
  }, te = go(), nn = Ci(), Je = nn != null && nn.tenant_id && nn.id ? JSON.stringify([nn.tenant_id, nn.id]) : "", [, cf] = R.useState(0);
  R.useEffect(() => {
    if (typeof window > "u" || !Je) return;
    const y = (I) => {
      (I.key === Kl(Je) || I.key === null) && cf((W) => W + 1);
    };
    return window.addEventListener("storage", y), () => window.removeEventListener("storage", y);
  }, [Je]);
  const Ne = Je ? il(Je) : void 0, Mn = re || !Je || !!Ne, b = h === te ? c : null, D = f === te ? x : null, wo = tn === te ? Ut : "", So = tn === te ? Yl : "", Fn = R.useRef(0), rn = R.useRef(null), it = (y, I) => y === go() && Fn.current === I;
  R.useEffect(() => {
    var W;
    const y = new AbortController(), I = ++Fn.current;
    return (W = rn.current) == null || W.abort(), v(null), O(null), h !== te && (Ce(""), rt("")), E(te), De(!0), e(`${Ni}/snapshot`, { signal: y.signal }).then((B) => {
      if (!(y.signal.aborted || !it(te, I))) {
        if ((B == null ? void 0 : B.schema_version) !== 1 || !Array.isArray(B.nodes)) throw new Error("Cordis治理契约版本不匹配");
        v(B), m(te), _((fe) => B.nodes.some((Ie) => Ie.entry_id === fe) ? fe : null);
      }
    }).catch((B) => {
      !y.signal.aborted && it(te, I) && Ce(ji(B));
    }).finally(() => {
      !y.signal.aborted && it(te, I) && De(!1);
    }), () => {
      var B;
      y.abort(), (B = rn.current) == null || B.abort(), Fn.current++;
    };
  }, [e, te, L]);
  const ut = (b == null ? void 0 : b.nodes) || [], zr = Gp(ut, A, Be, lt), Gl = t ? ut.filter((y) => y.registration_id === t) : [], ko = R.useRef("");
  R.useEffect(() => {
    if (!b || !t) return;
    const y = JSON.stringify([te, t]);
    if (ko.current === y) return;
    ko.current = y;
    const I = b.nodes.filter((W) => W.registration_id === t);
    _(I.some((W) => W.entry_id === (n == null ? void 0 : n.entryId)) ? n.entryId : I.length === 1 ? I[0].entry_id : null), O(null);
  }, [b, t, te]), R.useEffect(() => {
    b && (r == null || r({ entryId: S ?? void 0, query: Be, layer: A, attention: lt }));
  }, [te, b, S, Be, A, lt]);
  const _o = R.useRef(null);
  R.useEffect(() => {
    const y = _o.current;
    if (!y || !S) return;
    const I = () => {
      const B = Array.from(y.querySelectorAll("button")).find((fe) => fe.dataset.entryId === S);
      B && (y.scrollTop = B.offsetTop - (y.clientHeight - B.offsetHeight) / 2, B.scrollIntoView({ block: "nearest", inline: "nearest" }));
    };
    if (I(), typeof ResizeObserver > "u") return;
    const W = new ResizeObserver(I);
    return W.observe(y), () => W.disconnect();
  }, [S, b, A, Be]);
  const k = ut.find((y) => y.entry_id === S), $t = R.useRef(null), ff = (y) => {
    !k || !ut.some((I) => I.entry_id === y) || ($t.current ?? ($t.current = { id: k.entry_id, query: Be, layer: A, attention: lt }), He(""), J("all"), We(!1), _(y), O(null));
  }, df = () => {
    const y = $t.current;
    $t.current = null, y && (He(y.query), J(y.layer), We(y.attention), _(ut.some((I) => I.entry_id === y.id) ? y.id : null), O(null));
  };
  R.useEffect(() => {
    $t.current = null;
  }, [te]);
  const Xl = ut.find((y) => y.node_type === "group" && y.read_only_reason === "product_root_protected");
  C || Xl != null && Xl.entry_id;
  const Zl = k && (k.retired === !0 || k.desired_enabled !== !0 || k.effective_enabled !== !0), Jl = (k == null ? void 0 : k.retired) === !0 ? "该条目已退役，请先恢复退役，再按需启用。" : (k == null ? void 0 : k.desired_enabled) !== !0 ? "该条目已停用，请先启用，再预览更新并重载。" : "当前装配未生效，请先启用该条目及所属分组，再预览更新并重载。", pf = (y) => {
    let I = 0, W = y, B = /* @__PURE__ */ new Set([y.entry_id]);
    for (; W.parent_id; ) {
      const fe = ut.find((Ie) => Ie.entry_id === W.parent_id);
      if (!fe || B.has(fe.entry_id)) break;
      B.add(fe.entry_id), I++, W = fe;
    }
    return Math.min(I, 6);
  }, ql = async (y, I = !1, W = {}) => {
    var Un, yt, At;
    if (!b || Mn || il(Je) || y !== "create" && !k) return;
    if (y === "reload" && Zl) {
      Ce(Jl), E(te);
      return;
    }
    const B = te, fe = ++Fn.current, Ie = new AbortController();
    (Un = rn.current) == null || Un.abort(), rn.current = Ie, De(!0), Ce(""), rt(""), O(null), E(B);
    try {
      const $n = await e(`${Ni}/preview`, { method: "POST", headers: { "Content-Type": "application/json" }, signal: Ie.signal, body: JSON.stringify({ expected_revision: b.config_revision, operation: y, ...y === "create" ? {} : { entry_id: k == null ? void 0 : k.entry_id }, ...W }) });
      it(B, fe) && !Ie.signal.aborted && (O({ ...$n, target: y === "create" ? void 0 : { entryId: k == null ? void 0 : k.entry_id, instanceId: (yt = k == null ? void 0 : k.instance) == null ? void 0 : yt.instance_id, generation: (At = k == null ? void 0 : k.instance) == null ? void 0 : At.generation } }), a(B));
    } catch ($n) {
      it(B, fe) && !Ie.signal.aborted && Ce(ji($n));
    } finally {
      it(B, fe) && !Ie.signal.aborted && De(!1);
    }
  }, mf = async () => {
    var B, fe, Ie;
    if (!D || Mn || il(Je) || (B = D.blocking_reasons) != null && B.length) return;
    if (!b || D.expected_revision !== b.config_revision || D.runtime_id !== b.runtime_id || Number.isFinite(Date.parse(D.expires_at)) && Date.parse(D.expires_at) <= Date.now()) {
      O(null), Ce("操作预览已过期或实例发生变化，请刷新后重新发起。"), E(te);
      return;
    }
    if (!Qp(Je, { previewId: D.preview_id, operation: D.operation, runtimeId: D.runtime_id, revision: D.expected_revision, ...D.target, catalogDigest: (fe = D.catalog) == null ? void 0 : fe.new_catalog_sha256, submittedAt: (/* @__PURE__ */ new Date()).toISOString() })) {
      Ce("无法保存本次提交记录，未发送装配变更。请检查浏览器存储后重试。"), E(te);
      return;
    }
    const y = te, I = ++Fn.current, W = new AbortController();
    (Ie = rn.current) == null || Ie.abort(), rn.current = W, De(!0), Ce(""), rt(""), E(y);
    try {
      const Un = D.catalog ? "catalog" : ["create", "move", "isolate", "remove"].includes(D.operation) ? "groups" : "entries", yt = await e(`${Ni}/apply`, { method: "POST", headers: { "Content-Type": "application/json" }, signal: W.signal, body: JSON.stringify({ preview_id: D.preview_id, expected_revision: D.expected_revision }) }), At = yt == null ? void 0 : yt.application;
      if ((At === "applied" || At === "failed") && Vp(Je, D.preview_id), !it(y, I) || W.signal.aborted) return;
      O(null), rt(At === "applied" ? D.catalog ? "声明接入已应用；正在重读实际运行状态，插件功能仍需验证。" : D.operation === "reload" ? "更新并重载已应用；正在重读实际运行状态，更新效果仍需实际验证。" : "配置已应用；正在重读实际运行状态。" : At === "failed" ? "应用失败，需查看原因。" : "配置结果未知，需核对原提交。"), T(($n) => $n + 1);
    } catch (Un) {
      it(y, I) && !W.signal.aborted && (Ce(ji(Un)), O(null), T((yt) => yt + 1));
    } finally {
      it(y, I) && !W.signal.aborted && De(!1);
    }
  };
  return /* @__PURE__ */ p.jsxs("section", { className: "pg-governance cordis-governance", children: [
    /* @__PURE__ */ p.jsxs("div", { className: "pg-heading", children: [
      /* @__PURE__ */ p.jsxs("div", { children: [
        l && /* @__PURE__ */ p.jsx("button", { type: "button", className: "btn sm", onClick: l, children: i }),
        /* @__PURE__ */ p.jsx("h3", { children: t ? "插件启停" : "插件装配" }),
        /* @__PURE__ */ p.jsx("p", { children: t ? "按当前插件的真实装配项预览影响，确认后读回运行状态；停用保留数据。" : "查看插件在 Cordis 中的实际装配、运行状态和依赖；按稳定标识进入对应治理页面。" })
      ] }),
      /* @__PURE__ */ p.jsx("button", { className: "btn", disabled: re, onClick: () => {
        Ce(""), rt(""), T((y) => y + 1);
      }, children: "刷新运行状态" })
    ] }),
    /* @__PURE__ */ p.jsx("p", { className: "muted", children: "启停只作用于本 FDE。版本更新与回退沿下方批准版本目录。" }),
    wo && /* @__PURE__ */ p.jsx("p", { role: "alert", className: "asset-notice asset-error", children: wo }),
    So && /* @__PURE__ */ p.jsx("p", { role: "status", className: "pg-notice", children: So }),
    Ne && /* @__PURE__ */ p.jsxs("aside", { className: "pg-panel", "aria-label": "未确认的装配提交", children: [
      /* @__PURE__ */ p.jsx("p", { role: "status", children: re && D ? "正在提交装配变更。" : "上次装配提交结果未知。可刷新查看现状；取得原提交的明确结果前，此页暂停提交变更。" }),
      /* @__PURE__ */ p.jsxs("details", { children: [
        /* @__PURE__ */ p.jsx("summary", { children: "查看原提交信息" }),
        /* @__PURE__ */ p.jsxs("p", { children: [
          Hs[Ne.operation] || Ne.operation,
          " · ",
          Ne.entryId || Ne.catalogDigest || "新增分组",
          " · ",
          Ne.submittedAt
        ] }),
        /* @__PURE__ */ p.jsxs("p", { children: [
          "预览号：",
          Ne.previewId,
          " · 运行实例：",
          Ne.runtimeId,
          " · 配置修订：",
          Ne.revision
        ] }),
        Ne.instanceId && /* @__PURE__ */ p.jsxs("p", { children: [
          "插件实例：",
          Ne.instanceId,
          " · 代次：",
          Ne.generation ?? "未提供"
        ] })
      ] })
    ] }),
    b ? /* @__PURE__ */ p.jsxs(p.Fragment, { children: [
      /* @__PURE__ */ p.jsxs("details", { className: "cordis-runtime-meta", children: [
        /* @__PURE__ */ p.jsxs("summary", { children: [
          b.observation.status === "fresh" ? "已取得当前装配快照" : af(b.observation),
          " · 运行实例与配置"
        ] }),
        /* @__PURE__ */ p.jsxs("p", { children: [
          "运行实例 ",
          b.runtime_id
        ] }),
        /* @__PURE__ */ p.jsxs("p", { children: [
          "配置 r",
          b.config_revision
        ] }),
        /* @__PURE__ */ p.jsxs("p", { children: [
          "观测时间 ",
          b.observed_at,
          " · 技术原因 ",
          b.observation.reason || "无"
        ] })
      ] }),
      /* @__PURE__ */ p.jsxs("div", { className: "pg-columns", children: [
        /* @__PURE__ */ p.jsxs("div", { className: "pg-panel", children: [
          /* @__PURE__ */ p.jsxs("div", { className: "cordis-tree-tools", children: [
            /* @__PURE__ */ p.jsxs("label", { children: [
              "搜索装配对象",
              /* @__PURE__ */ p.jsx("input", { className: "cfg-input", value: Be, onChange: (y) => He(y.target.value), placeholder: "名称或标识" })
            ] }),
            /* @__PURE__ */ p.jsx("button", { type: "button", className: "btn sm", "aria-pressed": lt, onClick: () => We((y) => !y), children: "停用与未就绪" }),
            /* @__PURE__ */ p.jsx("div", { className: "cordis-role-filters", role: "group", "aria-label": "职责筛选", children: [["all", "全部职责"], ...ku].map(([y, I]) => /* @__PURE__ */ p.jsx("button", { type: "button", className: "cordis-role-tag role-" + y, "aria-pressed": A === y, onClick: () => J(y), children: I }, y)) })
          ] }),
          /* @__PURE__ */ p.jsxs("p", { className: "muted", children: [
            "匹配 ",
            zr.matches.size,
            " 项；保留上级路径。点条目查看依赖与提供方。"
          ] }),
          t && /* @__PURE__ */ p.jsx("p", { role: "status", children: Gl.length === 1 ? "已定位登记插件的装配项" : Gl.length > 1 ? `该插件有 ${Gl.length} 个装配项，请选择具体实例。` : "当前实例未提供该登记插件的装配项；完整树仍保留。" }),
          /* @__PURE__ */ p.jsx("div", { className: "cordis-tree", ref: _o, children: zr.nodes.map((y) => {
            var I;
            return /* @__PURE__ */ p.jsxs("button", { "data-entry-id": y.entry_id, className: "btn cordis-tree-entry", style: { "--cordis-indent": `${12 + pf(y) * 18}px` }, "aria-pressed": S === y.entry_id, disabled: re, onClick: () => {
              _(y.entry_id), O(null);
            }, children: [
              /* @__PURE__ */ p.jsxs("span", { className: "cordis-entry-body", children: [
                /* @__PURE__ */ p.jsxs("span", { children: [
                  y.node_type === "group" ? "▸ " : "◇ ",
                  Ws(y)
                ] }),
                /* @__PURE__ */ p.jsxs("small", { className: "cordis-entry-state", children: [
                  /* @__PURE__ */ p.jsx("span", { className: "cordis-state is-" + Vs(y), children: Qs(y) }),
                  !zr.matches.has(y.entry_id) && /* @__PURE__ */ p.jsx("span", { children: "上级路径" })
                ] })
              ] }),
              /* @__PURE__ */ p.jsx("span", { className: "cordis-role-tag role-" + _u(y), children: (I = ku.find(([W]) => W === _u(y))) == null ? void 0 : I[1] })
            ] }, y.entry_id);
          }) }),
          !zr.nodes.length && /* @__PURE__ */ p.jsx("p", { children: ut.length ? "没有匹配的装配条目。" : "当前没有可观察条目。" })
        ] }),
        /* @__PURE__ */ p.jsxs("div", { className: "pg-panel", children: [
          $t.current && /* @__PURE__ */ p.jsx("button", { type: "button", className: "btn sm", onClick: df, children: "返回原调用方" }),
          k ? /* @__PURE__ */ p.jsxs(p.Fragment, { children: [
            /* @__PURE__ */ p.jsx("h4", { children: Ws(k) }),
            /* @__PURE__ */ p.jsxs("p", { className: "muted", children: [
              k.description || "尚未提供用途说明",
              " · ",
              k.node_type === "group" ? "运行分组" : "插件条目"
            ] }),
            /* @__PURE__ */ p.jsxs("div", { className: "cordis-summary", role: "status", children: [
              /* @__PURE__ */ p.jsx("span", { className: "cordis-state is-" + Vs(k), children: Qs(k) }),
              /* @__PURE__ */ p.jsxs("p", { children: [
                "配置：",
                k.desired_enabled ? "启用" : "停用",
                k.desired_enabled && !k.effective_enabled ? "；所属装配条件尚未生效" : ""
              ] })
            ] }),
            k.observation.status !== "fresh" && /* @__PURE__ */ p.jsx("p", { role: "status", children: Xp(k) }),
            k.read_only_reason && /* @__PURE__ */ p.jsx("p", { role: "status", children: Zp(k.read_only_reason) }),
            k.registration_id && o && u.includes(k.registration_id) && /* @__PURE__ */ p.jsx("button", { className: "btn", onClick: () => o(k.registration_id), children: "打开插件治理" }),
            /* @__PURE__ */ p.jsx(p.Fragment, { children: s && /* @__PURE__ */ p.jsx("button", { className: "btn", onClick: () => s(k.entry_id), children: "查看接线" }) }),
            /* @__PURE__ */ p.jsxs("details", { className: "cordis-governance-facts", children: [
              /* @__PURE__ */ p.jsx("summary", { children: "登记、声明与退役" }),
              /* @__PURE__ */ p.jsxs("p", { children: [
                "登记关联：",
                k.registration_id || "未提供对应产品登记；不代表未声明或未装配"
              ] }),
              /* @__PURE__ */ p.jsxs("p", { children: [
                "声明依赖：",
                k.dependencies.length,
                " 项；提供服务：",
                k.provides.length,
                " 项。目录草稿/发布在对应插件详情查看，不从装配状态推断。"
              ] }),
              /* @__PURE__ */ p.jsxs("p", { children: [
                "退役：",
                typeof k.retired == "boolean" ? k.retired ? "已标记退役" : "未标记退役" : "当前运行版本未提供退役事实"
              ] }),
              /* @__PURE__ */ p.jsx("p", { children: "退役标记不代替实例退出结果；实例状态以上方当前读回为准。退役保留包和业务数据，恢复退役后保持停用。" })
            ] }),
            /* @__PURE__ */ p.jsx(Wp, { description: k.description, explanation: k.explanation }),
            /* @__PURE__ */ p.jsxs("details", { className: "cordis-runtime-meta", children: [
              /* @__PURE__ */ p.jsx("summary", { children: "技术标识、实例与版本" }),
              /* @__PURE__ */ p.jsxs("p", { children: [
                "原技术名称：",
                k.technical_label || "未提供"
              ] }),
              /* @__PURE__ */ p.jsxs("p", { children: [
                "名称来源：",
                un(k.label_source || k.description_source || "未提供")
              ] }),
              /* @__PURE__ */ p.jsxs("p", { children: [
                "说明来源：",
                un(k.explanation_source || "未提供")
              ] }),
              /* @__PURE__ */ p.jsxs("p", { children: [
                "装配条目：",
                k.entry_id
              ] }),
              /* @__PURE__ */ p.jsxs("p", { children: [
                "模块：",
                k.module_name
              ] }),
              /* @__PURE__ */ p.jsxs("p", { children: [
                "只读技术原因：",
                k.read_only_reason || "无"
              ] }),
              /* @__PURE__ */ p.jsxs("p", { children: [
                "观测：",
                k.observation.status,
                " · ",
                k.observation.reason || "无"
              ] }),
              /* @__PURE__ */ p.jsxs("p", { children: [
                "登记标识：",
                k.registration_id || "未提供"
              ] }),
              /* @__PURE__ */ p.jsxs("p", { children: [
                "配置实际生效：",
                k.effective_enabled ? "是" : "否"
              ] }),
              /* @__PURE__ */ p.jsxs("p", { children: [
                "业务核验：",
                ((Eo = k.availability) == null ? void 0 : Eo.status) === "available" ? "可用" : ((xo = k.availability) == null ? void 0 : xo.status) === "unavailable" ? "不可用" : "未核验",
                "；本人访问：",
                ((Co = k.access) == null ? void 0 : Co.status) === "allowed" ? "已许可" : ((No = k.access) == null ? void 0 : No.status) === "denied" ? "拒绝" : "未核验"
              ] }),
              /* @__PURE__ */ p.jsxs("p", { children: [
                "实例：",
                ((jo = k.instance) == null ? void 0 : jo.instance_id) || "未创建",
                " · 代次 ",
                ((Po = k.instance) == null ? void 0 : Po.generation) ?? "未提供"
              ] }),
              /* @__PURE__ */ p.jsxs("p", { children: [
                "原生状态：",
                ((zo = k.instance) == null ? void 0 : zo.raw_state) ?? "未提供",
                " · Cordis ",
                ((Lo = k.instance) == null ? void 0 : Lo.cordis_version) || "版本未提供"
              ] })
            ] }),
            /* @__PURE__ */ p.jsxs("details", { children: [
              /* @__PURE__ */ p.jsx("summary", { children: "依赖与作用域" }),
              k.dependencies.map((y) => /* @__PURE__ */ p.jsxs("p", { children: [
                y.service,
                " · ",
                y.status,
                " · ",
                y.scope || "未提供作用域",
                " · ",
                y.provider_entry_id && y.provider_entry_id !== k.entry_id && ut.some((I) => I.entry_id === y.provider_entry_id) ? /* @__PURE__ */ p.jsx("button", { type: "button", className: "pg-link", onClick: () => ff(y.provider_entry_id), children: "查看提供方" }) : y.provider_entry_id ? "当前快照不可定位" : "未绑定"
              ] }, `${y.service}:${y.provider_entry_id || ""}`)),
              k.provides.map((y) => /* @__PURE__ */ p.jsxs("p", { children: [
                "提供 ",
                y.service,
                " · ",
                y.scope || "未提供作用域"
              ] }, `provide:${y.service}`)),
              k.isolation.map((y) => /* @__PURE__ */ p.jsxs("p", { children: [
                "隔离 ",
                y.service,
                " · ",
                y.scope
              ] }, `isolation:${y.service}`))
            ] }),
            /* @__PURE__ */ p.jsxs("div", { className: "pg-actions", children: [
              /* @__PURE__ */ p.jsx("button", { className: "btn", disabled: Mn || !!k.read_only_reason || k.retired === !0, onClick: () => void ql(k.desired_enabled ? "disable" : "enable"), children: k.desired_enabled ? "停用" : "启用" }),
              /* @__PURE__ */ p.jsx("button", { className: "btn", disabled: !0, title: Zl ? Jl : void 0, onClick: () => void ql("reload"), children: "更新沿批准版本" }),
              k.node_type === "plugin" && typeof k.retired == "boolean" && /* @__PURE__ */ p.jsx("button", { className: "btn", disabled: Mn || !!k.read_only_reason, onClick: () => void ql(k.retired ? "restore" : "retire"), children: k.retired ? "恢复退役" : "退役" }),
              !1
            ] }),
            Zl && /* @__PURE__ */ p.jsx("p", { role: "status", className: "muted", children: Jl })
          ] }) : /* @__PURE__ */ p.jsx("p", { children: "选择一个真实装配条目，查看状态与影响。" })
        ] })
      ] })
    ] }) : /* @__PURE__ */ p.jsx("p", { role: "status", children: re ? "正在读取插件装配实例…" : "当前无法读取插件装配实例；不显示旧宿主状态。" }),
    !1,
    !1,
    D && /* @__PURE__ */ p.jsx(Bp, { title: `确认${Hs[D.operation] || "装配操作"}`, onClose: () => {
      re || O(null);
    }, children: /* @__PURE__ */ p.jsxs("div", { "aria-label": "操作预览", children: [
      D.catalog && /* @__PURE__ */ p.jsxs(p.Fragment, { children: [
        /* @__PURE__ */ p.jsxs("p", { className: "cordis-runtime-meta", children: [
          "当前目录 ",
          D.catalog.old_catalog_sha256
        ] }),
        /* @__PURE__ */ p.jsxs("p", { className: "cordis-runtime-meta", children: [
          "目标目录 ",
          D.catalog.new_catalog_sha256
        ] }),
        /* @__PURE__ */ p.jsxs("p", { children: [
          "保持停用且未创建代码包：",
          un(D.catalog.retained_disabled_unfixed_ids)
        ] })
      ] }),
      ["retire", "restore"].includes(D.operation) && /* @__PURE__ */ p.jsx("p", { children: D.operation === "retire" ? "将停用并标记退役，不删除包或业务数据。" : "仅撤销退役标记，恢复后仍保持停用。" }),
      /* @__PURE__ */ p.jsxs("p", { children: [
        "运行实例 ",
        D.runtime_id,
        " · 配置 r",
        D.expected_revision,
        " · 有效至 ",
        D.expires_at
      ] }),
      /* @__PURE__ */ p.jsxs("p", { children: [
        "变化：",
        un(D.changes)
      ] }),
      /* @__PURE__ */ p.jsxs("p", { children: [
        "受影响调用方：",
        un(D.affected_consumers)
      ] }),
      /* @__PURE__ */ p.jsxs("p", { children: [
        "重载影响：",
        un(D.reload)
      ] }),
      ((To = D.blocking_reasons) == null ? void 0 : To.length) > 0 && /* @__PURE__ */ p.jsxs("p", { role: "alert", children: [
        "阻止原因：",
        D.blocking_reasons.join("；")
      ] }),
      /* @__PURE__ */ p.jsxs("div", { className: "pg-actions", children: [
        /* @__PURE__ */ p.jsx("button", { className: "btn", disabled: re, onClick: () => O(null), children: "取消" }),
        /* @__PURE__ */ p.jsx("button", { className: "btn primary", disabled: Mn || !!((Oo = D.blocking_reasons) != null && Oo.length), onClick: () => void mf(), children: "确认应用并读回" })
      ] })
    ] }) })
  ] });
}
const Pi = document.getElementById("real-assembly");
async function Ks(e, t = {}) {
  var i;
  if (e != "/auth/me" && !/^\/api\/v1\/platform-governance\/(snapshot|preview|apply)$/.test(e)) throw Error("此动作不在 FDE 装配页范围内。");
  const n = new Headers(t.headers);
  n.set("Authorization", "Bearer " + sf());
  const r = await fetch(e, { ...t, headers: n, credentials: "same-origin", redirect: "error" });
  if (r.status === 401)
    throw (i = window.top) == null || i.location.replace("/login?return_to=/workspace/governance"), Error("请登录 FDE。");
  const l = await r.json();
  if (!r.ok) throw Object.assign(Error(typeof l.detail == "string" ? l.detail : "无法读取本台装配。"), { status: r.status });
  return l;
}
Ks("/auth/me").then((e) => {
  Hp(e), uf(Pi).render(/* @__PURE__ */ p.jsx(qp, { request: Ks }));
}).catch((e) => {
  Pi.setAttribute("role", "alert"), Pi.textContent = e.message;
});
