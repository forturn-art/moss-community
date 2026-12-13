// apps/web/node_modules/i18next/dist/esm/i18next.js
var isString = (obj) => typeof obj === "string";
var defer = () => {
  let res;
  let rej;
  const promise = new Promise((resolve, reject) => {
    res = resolve;
    rej = reject;
  });
  promise.resolve = res;
  promise.reject = rej;
  return promise;
};
var makeString = (object) => {
  if (object == null) return "";
  return String(object);
};
var isSafeLanguageCode = (code) => isString(code) && /^[A-Za-z0-9_@.-]{1,128}$/.test(code) && !code.includes("..") && !["__proto__", "constructor", "prototype"].includes(code);
var callbackApiOf = (plugin) => plugin?.callbackApi ?? plugin?.constructor?.callbackApi;
var copy = (a, s, t2) => {
  a.forEach((m) => {
    if (s[m]) t2[m] = s[m];
  });
};
var lastOfPathSeparatorRegExp = /###/g;
var cleanKey = (key) => key && key.includes("###") ? key.replace(lastOfPathSeparatorRegExp, ".") : key;
var canNotTraverseDeeper = (object) => !object || isString(object);
var getLastOfPath = (object, path, Empty) => {
  const stack = !isString(path) ? path : path.split(".");
  let stackIndex = 0;
  while (stackIndex < stack.length - 1) {
    if (canNotTraverseDeeper(object)) return {};
    const key = cleanKey(stack[stackIndex]);
    if (!object[key] && Empty) object[key] = new Empty();
    if (Object.prototype.hasOwnProperty.call(object, key)) {
      object = object[key];
    } else {
      object = {};
    }
    ++stackIndex;
  }
  if (canNotTraverseDeeper(object)) return {};
  return {
    obj: object,
    k: cleanKey(stack[stackIndex])
  };
};
var setPath = (object, path, newValue) => {
  const {
    obj,
    k
  } = getLastOfPath(object, path, Object);
  if (obj !== void 0 || path.length === 1) {
    obj[k] = newValue;
    return;
  }
  let e = path[path.length - 1];
  let p = path.slice(0, path.length - 1);
  let last = getLastOfPath(object, p, Object);
  while (last.obj === void 0 && p.length) {
    e = `${p[p.length - 1]}.${e}`;
    p = p.slice(0, p.length - 1);
    last = getLastOfPath(object, p, Object);
    if (last?.obj && typeof last.obj[`${last.k}.${e}`] !== "undefined") {
      last.obj = void 0;
    }
  }
  last.obj[`${last.k}.${e}`] = newValue;
};
var pushPath = (object, path, newValue, concat) => {
  const {
    obj,
    k
  } = getLastOfPath(object, path, Object);
  obj[k] = obj[k] || [];
  obj[k].push(newValue);
};
var getPath = (object, path) => {
  const {
    obj,
    k
  } = getLastOfPath(object, path);
  if (!obj) return void 0;
  if (!Object.prototype.hasOwnProperty.call(obj, k)) return void 0;
  return obj[k];
};
var getPathWithDefaults = (data2, defaultData, key) => {
  const value = getPath(data2, key);
  if (value !== void 0) {
    return value;
  }
  return getPath(defaultData, key);
};
var deepExtend = (target, source2, overwrite) => {
  for (const prop in source2) {
    if (prop !== "__proto__" && prop !== "constructor") {
      if (Object.prototype.hasOwnProperty.call(target, prop)) {
        if (isString(target[prop]) || target[prop] instanceof String || isString(source2[prop]) || source2[prop] instanceof String) {
          if (overwrite) target[prop] = source2[prop];
        } else {
          deepExtend(target[prop], source2[prop], overwrite);
        }
      } else {
        target[prop] = source2[prop];
      }
    }
  }
  return target;
};
var regexEscape = (str) => str.replace(/[\-\[\]\/\{\}\(\)\*\+\?\.\\\^\$\|]/g, "\\$&");
var _entityMap = {
  "&": "&amp;",
  "<": "&lt;",
  ">": "&gt;",
  '"': "&quot;",
  "'": "&#39;",
  "/": "&#x2F;"
};
var escape = (data2) => {
  if (isString(data2)) {
    return data2.replace(/[&<>"'\/]/g, (s) => _entityMap[s]);
  }
  return data2;
};
var RegExpCache = class {
  constructor(capacity) {
    this.capacity = capacity;
    this.regExpMap = /* @__PURE__ */ new Map();
    this.regExpQueue = [];
  }
  getRegExp(pattern) {
    const regExpFromCache = this.regExpMap.get(pattern);
    if (regExpFromCache !== void 0) {
      return regExpFromCache;
    }
    const regExpNew = new RegExp(pattern);
    if (this.regExpQueue.length === this.capacity) {
      this.regExpMap.delete(this.regExpQueue.shift());
    }
    this.regExpMap.set(pattern, regExpNew);
    this.regExpQueue.push(pattern);
    return regExpNew;
  }
};
var chars = [" ", ",", "?", "!", ";"];
var looksLikeObjectPathRegExpCache = new RegExpCache(20);
var looksLikeObjectPath = (key, nsSeparator, keySeparator) => {
  nsSeparator = nsSeparator || "";
  keySeparator = keySeparator || "";
  const possibleChars = chars.filter((c) => !nsSeparator.includes(c) && !keySeparator.includes(c));
  if (possibleChars.length === 0) return true;
  const r = looksLikeObjectPathRegExpCache.getRegExp(`(${possibleChars.map((c) => c === "?" ? "\\?" : c).join("|")})`);
  let matched = !r.test(key);
  if (!matched) {
    const ki = key.indexOf(keySeparator);
    if (ki > 0 && !r.test(key.substring(0, ki))) {
      matched = true;
    }
  }
  return matched;
};
var deepFind = (obj, path, keySeparator = ".") => {
  if (!obj) return void 0;
  if (obj[path]) {
    if (!Object.prototype.hasOwnProperty.call(obj, path)) return void 0;
    return obj[path];
  }
  const tokens = path.split(keySeparator);
  let current = obj;
  for (let i = 0; i < tokens.length; ) {
    if (!current || typeof current !== "object") {
      return void 0;
    }
    let next;
    let nextPath = "";
    for (let j = i; j < tokens.length; ++j) {
      if (j !== i) {
        nextPath += keySeparator;
      }
      nextPath += tokens[j];
      next = current[nextPath];
      if ((typeof next === "function" || nextPath === "__proto__") && !Object.prototype.hasOwnProperty.call(current, nextPath)) {
        next = void 0;
      }
      if (next !== void 0) {
        if (["string", "number", "boolean"].includes(typeof next) && j < tokens.length - 1) {
          continue;
        }
        i += j - i + 1;
        break;
      }
    }
    current = next;
  }
  return current;
};
var getCleanedCode = (code) => code?.replace(/_/g, "-");
var consoleLogger = {
  type: "logger",
  log(args) {
    this.output("log", args);
  },
  warn(args) {
    this.output("warn", args);
  },
  error(args) {
    this.output("error", args);
  },
  output(type, args) {
    console?.[type]?.apply?.(console, args);
  }
};
var Logger = class _Logger {
  constructor(concreteLogger, options = {}) {
    this.init(concreteLogger, options);
  }
  init(concreteLogger, options = {}) {
    this.prefix = options.prefix || "i18next:";
    this.logger = concreteLogger || consoleLogger;
    this.options = options;
    this.debug = options.debug;
    this.seen = /* @__PURE__ */ new Set();
  }
  log(...args) {
    return this.forward(args, "log", "", true);
  }
  warn(...args) {
    return this.forward(args, "warn", "", true);
  }
  error(...args) {
    return this.forward(args, "error", "");
  }
  deprecate(...args) {
    return this.forward(args, "warn", "WARNING DEPRECATED: ", true);
  }
  once(key, lvl, ...args) {
    if (!this.debug || this.seen.has(key) || this.seen.size >= 1e3) return null;
    this.seen.add(key);
    return this[lvl](...args);
  }
  forward(args, lvl, prefix, debugOnly) {
    if (debugOnly && !this.debug) return null;
    args = args.map((a) => isString(a) ? a.replace(/[\r\n\x00-\x1F\x7F]/g, " ") : a);
    if (isString(args[0])) args[0] = `${prefix}${this.prefix} ${args[0]}`;
    return this.logger[lvl](args);
  }
  create(moduleName) {
    return new _Logger(this.logger, {
      ...{
        prefix: `${this.prefix}:${moduleName}:`
      },
      ...this.options
    });
  }
  clone(options) {
    options = options || this.options;
    options.prefix = options.prefix || this.prefix;
    return new _Logger(this.logger, options);
  }
};
var baseLogger = new Logger();
var EventEmitter = class {
  constructor() {
    this.observers = {};
  }
  on(events, listener) {
    events.split(" ").forEach((event) => {
      if (!this.observers[event]) this.observers[event] = /* @__PURE__ */ new Map();
      const numListeners = this.observers[event].get(listener) || 0;
      this.observers[event].set(listener, numListeners + 1);
    });
    return this;
  }
  off(events, listener) {
    (typeof events === "string" ? events.split(" ") : [events]).forEach((event) => {
      if (!this.observers[event]) return;
      if (!listener) {
        delete this.observers[event];
        return;
      }
      this.observers[event].delete(listener);
    });
  }
  once(event, listener) {
    const wrapper = (...args) => {
      listener(...args);
      this.off(event, wrapper);
    };
    this.on(event, wrapper);
    return this;
  }
  emit(event, ...args) {
    if (this.observers[event]) {
      const cloned = Array.from(this.observers[event].entries());
      cloned.forEach(([observer, numTimesAdded]) => {
        for (let i = 0; i < numTimesAdded; i++) {
          observer(...args);
        }
      });
    }
    if (this.observers["*"]) {
      const cloned = Array.from(this.observers["*"].entries());
      cloned.forEach(([observer, numTimesAdded]) => {
        for (let i = 0; i < numTimesAdded; i++) {
          observer(event, ...args);
        }
      });
    }
  }
};
var nonEmptyBundles = /* @__PURE__ */ new WeakSet();
var ResourceStore = class extends EventEmitter {
  constructor(data2, options = {
    ns: ["translation"],
    defaultNS: "translation"
  }) {
    super();
    this.data = data2 || {};
    this.options = options;
    this.logger = baseLogger.create("resourceStore");
    if (this.options.keySeparator === void 0) {
      this.options.keySeparator = ".";
    }
    if (this.options.ignoreJSONStructure === void 0) {
      this.options.ignoreJSONStructure = true;
    }
  }
  addNamespaces(ns) {
    if (!this.options.ns.includes(ns)) {
      this.options.ns.push(ns);
    }
  }
  removeNamespaces(ns) {
    const index = this.options.ns.indexOf(ns);
    if (index > -1) {
      this.options.ns.splice(index, 1);
    }
  }
  deprecateDottedLng(method) {
    this.logger.once(method, "deprecate", `${method}: a dotted language ('en.translation.key') that carries the namespace and key is removed in v27; pass language, namespace and key as separate arguments`);
  }
  getResource(lng, ns, key, options = {}) {
    const keySeparator = options.keySeparator !== void 0 ? options.keySeparator : this.options.keySeparator;
    const ignoreJSONStructure = options.ignoreJSONStructure !== void 0 ? options.ignoreJSONStructure : this.options.ignoreJSONStructure;
    let path;
    if (lng.includes(".")) {
      this.deprecateDottedLng("getResource");
      path = lng.split(".");
    } else {
      path = [lng, ns];
      if (key) {
        if (Array.isArray(key)) {
          path.push(...key);
        } else if (isString(key) && keySeparator) {
          path.push(...key.split(keySeparator));
        } else {
          path.push(key);
        }
      }
    }
    const result = getPath(this.data, path);
    if (result == null && !ns && !key && lng.includes(".")) {
      lng = path[0];
      ns = path[1];
      key = path.slice(2).join(".");
    }
    if (result != null || !ignoreJSONStructure || !isString(key)) return result;
    return deepFind(this.data?.[lng]?.[ns], key, keySeparator);
  }
  addResource(lng, ns, key, value, options = {
    silent: false
  }) {
    const keySeparator = options.keySeparator !== void 0 ? options.keySeparator : this.options.keySeparator;
    let path = [lng, ns];
    if (key) path = path.concat(keySeparator ? key.split(keySeparator) : key);
    if (lng.includes(".")) {
      this.deprecateDottedLng("addResource");
      path = lng.split(".");
      value = ns;
      ns = path[1];
    }
    this.addNamespaces(ns);
    setPath(this.data, path, value);
    if (!options.silent) this.emit("added", lng, ns, key, value);
  }
  addResources(lng, ns, resources, options = {
    silent: false
  }) {
    for (const m in resources) {
      if (isString(resources[m]) || Array.isArray(resources[m])) this.addResource(lng, ns, m, resources[m], {
        silent: true
      });
    }
    if (!options.silent) this.emit("added", lng, ns, resources);
  }
  addResourceBundle(lng, ns, resources, deep, overwrite, options = {
    silent: false,
    skipCopy: false
  }) {
    let path = [lng, ns];
    if (lng.includes(".")) {
      this.deprecateDottedLng("addResourceBundle");
      path = lng.split(".");
      deep = resources;
      resources = ns;
      ns = path[1];
    }
    this.addNamespaces(ns);
    let pack = getPath(this.data, path) || {};
    if (!options.skipCopy) resources = JSON.parse(JSON.stringify(resources));
    if (deep) {
      deepExtend(pack, resources, overwrite);
    } else {
      pack = {
        ...pack,
        ...resources
      };
    }
    setPath(this.data, path, pack);
    if (!options.silent) this.emit("added", lng, ns, resources);
  }
  removeResourceBundle(lng, ns) {
    if (this.hasResourceBundle(lng, ns)) {
      delete this.data[lng][ns];
    }
    this.removeNamespaces(ns);
    this.emit("removed", lng, ns);
  }
  hasResourceBundle(lng, ns) {
    return this.getResource(lng, ns) !== void 0;
  }
  getResourceBundle(lng, ns) {
    if (!ns) ns = this.options.defaultNS;
    return this.getResource(lng, ns);
  }
  getDataByLanguage(lng) {
    return this.data[lng];
  }
  hasLanguageSomeTranslations(lng) {
    const data2 = this.getDataByLanguage(lng);
    const n = data2 && Object.keys(data2) || [];
    return !!n.find((v) => {
      const bundle = data2[v];
      if (nonEmptyBundles.has(bundle)) return true;
      if (!bundle || Object.keys(bundle).length === 0) return false;
      if (typeof bundle === "object") nonEmptyBundles.add(bundle);
      return true;
    });
  }
  toJSON() {
    return this.data;
  }
};
var postProcessor = {
  processors: {},
  addPostProcessor(module) {
    this.processors[module.name] = module;
  },
  handle(processors, value, key, options, translator) {
    processors.forEach((processor) => {
      value = this.processors[processor]?.process(value, key, options, translator) ?? value;
    });
    return value;
  }
};
var PATH_KEY = Symbol("i18next/PATH_KEY");
function createProxy() {
  const state = [];
  const handler = /* @__PURE__ */ Object.create(null);
  let proxy;
  handler.get = (target, key) => {
    proxy?.revoke?.();
    if (key === PATH_KEY) return state;
    state.push(key);
    proxy = Proxy.revocable(target, handler);
    return proxy.proxy;
  };
  return Proxy.revocable(/* @__PURE__ */ Object.create(null), handler).proxy;
}
function keysFromSelector(selector, opts) {
  const {
    [PATH_KEY]: path
  } = selector(createProxy());
  const keySeparator = opts?.keySeparator ?? ".";
  const nsSeparator = opts?.nsSeparator ?? ":";
  const strict = opts?.enableSelector === "strict";
  if (path.length > 1 && nsSeparator) {
    const ns = opts?.ns;
    const nsList = strict ? Array.isArray(ns) ? ns : ns ? [ns] : null : Array.isArray(ns) ? ns : null;
    if (nsList) {
      const candidates = strict ? nsList : nsList.length > 1 ? nsList.slice(1) : [];
      if (candidates.includes(path[0])) {
        return `${path[0]}${nsSeparator}${path.slice(1).join(keySeparator)}`;
      }
    }
  }
  return path.join(keySeparator);
}
var shouldHandleAsObject = (res) => !isString(res) && typeof res !== "boolean" && typeof res !== "number";
var Translator = class _Translator extends EventEmitter {
  constructor(services, options = {}) {
    super();
    copy(["resourceStore", "languageUtils", "pluralResolver", "interpolator", "backendConnector", "i18nFormat", "utils", "ownPostProcessors"], services, this);
    this.options = options;
    if (this.options.keySeparator === void 0) {
      this.options.keySeparator = ".";
    }
    this.logger = baseLogger.create("translator");
    this.checkedLoadedFor = {};
  }
  changeLanguage(lng) {
    if (lng) this.language = lng;
  }
  exists(key, o = {
    interpolation: {}
  }) {
    const opt = {
      ...o
    };
    if (key == null) return false;
    const resolved = this.resolve(key, opt);
    if (resolved?.res === void 0) return false;
    const isObject = shouldHandleAsObject(resolved.res);
    if (opt.returnObjects === false && isObject) {
      return false;
    }
    return true;
  }
  extractFromKey(key, opt) {
    let nsSeparator = opt.nsSeparator !== void 0 ? opt.nsSeparator : this.options.nsSeparator;
    if (nsSeparator === void 0) nsSeparator = ":";
    const keySeparator = opt.keySeparator !== void 0 ? opt.keySeparator : this.options.keySeparator;
    let namespaces = opt.ns || this.options.defaultNS || [];
    const wouldCheckForNsInKey = nsSeparator && key.includes(nsSeparator);
    const seemsNaturalLanguage = !this.options.userDefinedKeySeparator && !opt.keySeparator && !this.options.userDefinedNsSeparator && !opt.nsSeparator && !looksLikeObjectPath(key, nsSeparator, keySeparator);
    if (wouldCheckForNsInKey && !seemsNaturalLanguage) {
      const m = key.match(this.interpolator.nestingRegexp);
      if (m && m.length > 0) {
        return {
          key,
          namespaces: isString(namespaces) ? [namespaces] : namespaces
        };
      }
      const parts = key.split(nsSeparator);
      if (nsSeparator !== keySeparator || nsSeparator === keySeparator && this.options.ns.includes(parts[0])) namespaces = parts.shift();
      key = parts.join(keySeparator);
    }
    return {
      key,
      namespaces: isString(namespaces) ? [namespaces] : namespaces
    };
  }
  translate(keys3, o, lastKey) {
    let opt = typeof o === "object" ? {
      ...o
    } : o;
    if (typeof opt !== "object" && this.options.overloadTranslationOptionHandler) {
      opt = this.options.overloadTranslationOptionHandler(arguments);
    }
    if (typeof opt === "object") opt = {
      ...opt
    };
    if (!opt) opt = {};
    if (keys3 == null) return "";
    if (typeof keys3 === "function") keys3 = keysFromSelector(keys3, {
      ...this.options,
      ...opt
    });
    if (!Array.isArray(keys3)) keys3 = [String(keys3)];
    keys3 = keys3.map((k) => typeof k === "function" ? keysFromSelector(k, {
      ...this.options,
      ...opt
    }) : String(k));
    const returnDetails = opt.returnDetails !== void 0 ? opt.returnDetails : this.options.returnDetails;
    const keySeparator = opt.keySeparator !== void 0 ? opt.keySeparator : this.options.keySeparator;
    const {
      key,
      namespaces
    } = this.extractFromKey(keys3[keys3.length - 1], opt);
    const namespace = namespaces[namespaces.length - 1];
    let nsSeparator = opt.nsSeparator !== void 0 ? opt.nsSeparator : this.options.nsSeparator;
    if (nsSeparator === void 0) nsSeparator = ":";
    const lng = opt.lng || this.language;
    const appendNamespaceToCIMode = opt.appendNamespaceToCIMode || this.options.appendNamespaceToCIMode;
    if (lng?.toLowerCase() === "cimode") {
      if (appendNamespaceToCIMode) {
        if (returnDetails) {
          return {
            res: `${namespace}${nsSeparator}${key}`,
            usedKey: key,
            exactUsedKey: key,
            usedLng: lng,
            usedNS: namespace,
            usedParams: this.getUsedParamsDetails(opt)
          };
        }
        return `${namespace}${nsSeparator}${key}`;
      }
      if (returnDetails) {
        return {
          res: key,
          usedKey: key,
          exactUsedKey: key,
          usedLng: lng,
          usedNS: namespace,
          usedParams: this.getUsedParamsDetails(opt)
        };
      }
      return key;
    }
    const resolved = this.resolve(keys3, opt);
    let res = resolved?.res;
    const resUsedKey = resolved?.usedKey || key;
    const resExactUsedKey = resolved?.exactUsedKey || key;
    const noObject = ["[object Number]", "[object Function]", "[object RegExp]"];
    const joinArrays = opt.joinArrays !== void 0 ? opt.joinArrays : this.options.joinArrays;
    const handleAsObjectInI18nFormat = !this.i18nFormat || this.i18nFormat.handleAsObject;
    const needsPluralHandling = opt.count !== void 0 && !isString(opt.count);
    const hasDefaultValue = _Translator.hasDefaultValue(opt);
    const defaultValueSuffix = needsPluralHandling ? this.pluralResolver.getSuffix(lng, opt.count, opt) : "";
    const defaultValueSuffixOrdinalFallback = opt.ordinal && needsPluralHandling ? this.pluralResolver.getSuffix(lng, opt.count, {
      ordinal: false
    }) : "";
    const needsZeroSuffixLookup = needsPluralHandling && !opt.ordinal && opt.count === 0;
    const defaultValue = needsZeroSuffixLookup && opt[`defaultValue${this.options.pluralSeparator}zero`] || opt[`defaultValue${defaultValueSuffix}`] || opt[`defaultValue${defaultValueSuffixOrdinalFallback}`] || opt.defaultValue;
    let resForObjHndl = res;
    if (handleAsObjectInI18nFormat && !res && hasDefaultValue) {
      resForObjHndl = defaultValue;
    }
    const handleAsObject = shouldHandleAsObject(resForObjHndl);
    const resType = Object.prototype.toString.apply(resForObjHndl);
    if (handleAsObjectInI18nFormat && resForObjHndl && handleAsObject && !noObject.includes(resType) && !(isString(joinArrays) && Array.isArray(resForObjHndl))) {
      if (!opt.returnObjects && !this.options.returnObjects) {
        if (!this.options.returnedObjectHandler) {
          this.logger.warn("accessing an object - but returnObjects options is not enabled!");
          this.logger.once("returnedObject", "deprecate", "accessing an object without returnObjects returns a sentence about it today; from v27 t() returns the key, as for a missing key (returnedObjectHandler can keep today's text)");
        }
        const r = this.options.returnedObjectHandler ? this.options.returnedObjectHandler(resUsedKey, resForObjHndl, {
          ...opt,
          ns: namespaces
        }) : `key '${key} (${this.language})' returned an object instead of string.`;
        if (returnDetails) {
          resolved.res = r;
          resolved.usedParams = this.getUsedParamsDetails(opt);
          return resolved;
        }
        return r;
      }
      if (keySeparator) {
        const resTypeIsArray = Array.isArray(resForObjHndl);
        const copy2 = resTypeIsArray ? [] : {};
        const newKeyToUse = resTypeIsArray ? resExactUsedKey : resUsedKey;
        for (const m in resForObjHndl) {
          if (Object.prototype.hasOwnProperty.call(resForObjHndl, m)) {
            const deepKey = `${newKeyToUse}${keySeparator}${m}`;
            if (hasDefaultValue && !res) {
              copy2[m] = this.translate(deepKey, {
                ...opt,
                defaultValue: shouldHandleAsObject(defaultValue) ? defaultValue[m] : void 0,
                ...{
                  joinArrays: false,
                  ns: namespaces
                }
              });
            } else {
              copy2[m] = this.translate(deepKey, {
                ...opt,
                ...{
                  joinArrays: false,
                  ns: namespaces
                }
              });
            }
            if (copy2[m] === deepKey) copy2[m] = resForObjHndl[m];
          }
        }
        res = copy2;
      }
    } else if (handleAsObjectInI18nFormat && isString(joinArrays) && Array.isArray(res)) {
      res = res.join(joinArrays);
      if (res) res = this.extendTranslation(res, keys3, opt, resolved, lastKey);
    } else {
      let usedDefault = false;
      let usedKey = false;
      if (!this.isValidLookup(res) && hasDefaultValue) {
        usedDefault = true;
        res = defaultValue;
      }
      if (!this.isValidLookup(res)) {
        usedKey = true;
        res = key;
      }
      const missingKeyNoValueFallbackToKey = opt.missingKeyNoValueFallbackToKey || this.options.missingKeyNoValueFallbackToKey;
      const resForMissing = missingKeyNoValueFallbackToKey && usedKey ? void 0 : res;
      const updateMissing = hasDefaultValue && defaultValue !== res && this.options.updateMissing;
      if (usedKey || usedDefault || updateMissing) {
        this.logger.log(updateMissing ? "updateKey" : "missingKey", lng, namespace, needsPluralHandling && !updateMissing ? `${key}${this.pluralResolver.getSuffix(lng, opt.count, opt)}` : key, updateMissing ? defaultValue : res);
        if (keySeparator) {
          const fk = this.resolve(key, {
            ...opt,
            keySeparator: false
          });
          if (fk && fk.res) this.logger.warn("Seems the loaded translations were in flat JSON format instead of nested. Either set keySeparator: false on init or make sure your translations are published in nested format.");
        }
        let lngs = [];
        const fallbackLngs = this.languageUtils.getFallbackCodes(this.options.fallbackLng, opt.lng || this.language);
        if (this.options.saveMissingTo === "fallback" && fallbackLngs && fallbackLngs[0]) {
          for (let i = 0; i < fallbackLngs.length; i++) {
            lngs.push(fallbackLngs[i]);
          }
        } else if (this.options.saveMissingTo === "all") {
          lngs = this.languageUtils.toResolveHierarchy(opt.lng || this.language);
        } else {
          lngs.push(opt.lng || this.language);
        }
        const send = (l, k, specificDefaultValue) => {
          const defaultForMissing = hasDefaultValue && specificDefaultValue !== res ? specificDefaultValue : resForMissing;
          if (this.options.missingKeyHandler) {
            this.options.missingKeyHandler(l, namespace, k, defaultForMissing, updateMissing, opt);
          } else if (this.backendConnector?.saveMissing) {
            this.backendConnector.saveMissing(l, namespace, k, defaultForMissing, updateMissing, opt, void 0, this.utils?.hasLoadedNamespace);
          }
          this.emit("missingKey", l, namespace, k, res);
        };
        if (this.options.saveMissing) {
          if (this.options.saveMissingPlurals && needsPluralHandling) {
            lngs.forEach((language) => {
              const suffixes = this.pluralResolver.getSuffixes(language, opt);
              if (needsZeroSuffixLookup && opt[`defaultValue${this.options.pluralSeparator}zero`] && !suffixes.includes(`${this.options.pluralSeparator}zero`)) {
                suffixes.push(`${this.options.pluralSeparator}zero`);
              }
              suffixes.forEach((suffix) => {
                send([language], key + suffix, opt[`defaultValue${suffix}`] || defaultValue);
              });
            });
          } else {
            send(lngs, key, defaultValue);
          }
        }
      }
      res = this.extendTranslation(res, keys3, opt, resolved, lastKey);
      if (usedKey && res === key && this.options.appendNamespaceToMissingKey) {
        res = `${namespace}${nsSeparator}${key}`;
      }
      if ((usedKey || usedDefault) && this.options.parseMissingKeyHandler) {
        res = this.options.parseMissingKeyHandler(this.options.appendNamespaceToMissingKey ? `${namespace}${nsSeparator}${key}` : key, usedDefault ? res : void 0, opt);
      }
    }
    if (returnDetails) {
      resolved.res = res;
      resolved.usedParams = this.getUsedParamsDetails(opt);
      return resolved;
    }
    return res;
  }
  extendTranslation(res, key, opt, resolved, lastKey) {
    if (this.i18nFormat?.parse) {
      res = this.i18nFormat.parse(res, {
        ...this.options.interpolation.defaultVariables,
        ...opt
      }, opt.lng || this.language || resolved.usedLng, resolved.usedNS, resolved.usedKey, {
        resolved
      });
    } else if (!opt.skipInterpolation) {
      if (opt.interpolation) this.interpolator.init({
        ...opt,
        ...{
          interpolation: {
            ...this.options.interpolation,
            ...opt.interpolation
          }
        }
      });
      const skipOnVariables = isString(res) && (opt?.interpolation?.skipOnVariables !== void 0 ? opt.interpolation.skipOnVariables : this.options.interpolation.skipOnVariables);
      let nestBef;
      if (skipOnVariables) {
        const nb = res.match(this.interpolator.nestingRegexp);
        nestBef = nb && nb.length;
      }
      let data2 = opt.replace && !isString(opt.replace) ? opt.replace : opt;
      if (this.options.interpolation.defaultVariables) data2 = {
        ...this.options.interpolation.defaultVariables,
        ...data2
      };
      res = this.interpolator.interpolate(res, data2, opt.lng || this.language || resolved.usedLng, opt);
      if (skipOnVariables) {
        const na = res.match(this.interpolator.nestingRegexp);
        const nestAft = na && na.length;
        if (nestBef < nestAft) opt.nest = false;
      }
      if (!opt.lng && resolved && resolved.res) opt.lng = this.language || resolved.usedLng;
      if (opt.nest !== false) res = this.interpolator.nest(res, (...args) => {
        if (lastKey?.[0] === args[0] && !opt.context) {
          this.logger.warn(`It seems you are nesting recursively key: ${args[0]} in key: ${key[0]}`);
          return null;
        }
        return this.translate(...args, key);
      }, opt);
      if (opt.interpolation) this.interpolator.reset();
    }
    const postProcess = opt.postProcess || this.options.postProcess;
    const postProcessorNames = isString(postProcess) ? [postProcess] : postProcess;
    if (res != null && postProcessorNames?.length && opt.applyPostProcessor !== false) {
      postProcessorNames.forEach((name) => {
        if (this.logger.debug && postProcessor.processors[name] && this.ownPostProcessors && !this.ownPostProcessors.has(name)) {
          this.logger.once(name, "deprecate", `postProcess: '${name}' was registered with use() on another i18next instance; from v27 post-processors are per instance, so call use() with it on this instance too`);
        }
      });
      res = postProcessor.handle(postProcessorNames, res, key, this.options && this.options.postProcessPassResolved ? {
        i18nResolved: {
          ...resolved,
          usedParams: this.getUsedParamsDetails(opt)
        },
        ...opt
      } : opt, this);
    }
    return res;
  }
  resolve(keys3, opt = {}) {
    let found;
    let usedKey;
    let exactUsedKey;
    let usedLng;
    let usedNS;
    if (isString(keys3)) keys3 = [keys3];
    if (Array.isArray(keys3)) keys3 = keys3.map((k) => typeof k === "function" ? keysFromSelector(k, {
      ...this.options,
      ...opt
    }) : k);
    keys3.forEach((k) => {
      if (this.isValidLookup(found)) return;
      const extracted = this.extractFromKey(k, opt);
      const key = extracted.key;
      usedKey = key;
      let namespaces = extracted.namespaces;
      if (this.options.fallbackNS) namespaces = namespaces.concat(this.options.fallbackNS);
      const needsPluralHandling = opt.count !== void 0 && !isString(opt.count);
      const needsZeroSuffixLookup = needsPluralHandling && !opt.ordinal && opt.count === 0;
      const needsContextHandling = opt.context !== void 0 && (isString(opt.context) || typeof opt.context === "number") && opt.context !== "";
      const codes = opt.lngs ? opt.lngs : this.languageUtils.toResolveHierarchy(opt.lng || this.language, opt.fallbackLng);
      namespaces.forEach((ns) => {
        if (this.isValidLookup(found)) return;
        usedNS = ns;
        if (!this.checkedLoadedFor[`${codes[0]}-${ns}`] && this.utils?.hasLoadedNamespace && !this.utils?.hasLoadedNamespace(usedNS)) {
          this.checkedLoadedFor[`${codes[0]}-${ns}`] = true;
          this.logger.warn(`key "${usedKey}" for languages "${codes.join(", ")}" won't get resolved as namespace "${usedNS}" was not yet loaded`, "This means something IS WRONG in your setup. You access the t function before i18next.init / i18next.loadNamespace / i18next.changeLanguage was done. Wait for the callback or Promise to resolve before accessing it!!!");
        }
        codes.forEach((code) => {
          if (this.isValidLookup(found)) return;
          usedLng = code;
          const finalKeys = [key];
          if (this.i18nFormat?.addLookupKeys) {
            this.i18nFormat.addLookupKeys(finalKeys, key, code, ns, opt);
          } else {
            let pluralSuffix;
            if (needsPluralHandling) pluralSuffix = this.pluralResolver.getSuffix(code, opt.count, opt);
            const zeroSuffix = `${this.options.pluralSeparator}zero`;
            const ordinalPrefix = `${this.options.pluralSeparator}ordinal${this.options.pluralSeparator}`;
            if (needsPluralHandling) {
              if (opt.ordinal && pluralSuffix.startsWith(ordinalPrefix)) {
                finalKeys.push(key + pluralSuffix.replace(ordinalPrefix, this.options.pluralSeparator));
              }
              finalKeys.push(key + pluralSuffix);
              if (needsZeroSuffixLookup) {
                finalKeys.push(key + zeroSuffix);
              }
            }
            if (needsContextHandling) {
              const contextKey = `${key}${this.options.contextSeparator || "_"}${opt.context}`;
              finalKeys.push(contextKey);
              if (needsPluralHandling) {
                if (opt.ordinal && pluralSuffix.startsWith(ordinalPrefix)) {
                  finalKeys.push(contextKey + pluralSuffix.replace(ordinalPrefix, this.options.pluralSeparator));
                }
                finalKeys.push(contextKey + pluralSuffix);
                if (needsZeroSuffixLookup) {
                  finalKeys.push(contextKey + zeroSuffix);
                }
              }
            }
          }
          let possibleKey;
          while (possibleKey = finalKeys.pop()) {
            if (!this.isValidLookup(found)) {
              exactUsedKey = possibleKey;
              found = this.getResource(code, ns, possibleKey, opt);
            }
          }
        });
      });
    });
    return {
      res: found,
      usedKey,
      exactUsedKey,
      usedLng,
      usedNS
    };
  }
  isValidLookup(res) {
    return res !== void 0 && !(!this.options.returnNull && res === null) && !(!this.options.returnEmptyString && res === "");
  }
  getResource(code, ns, key, options = {}) {
    if (this.i18nFormat?.getResource) return this.i18nFormat.getResource(code, ns, key, options);
    return this.resourceStore.getResource(code, ns, key, options);
  }
  getUsedParamsDetails(options = {}) {
    const optionsKeys = ["defaultValue", "ordinal", "context", "replace", "lng", "lngs", "fallbackLng", "ns", "keySeparator", "nsSeparator", "returnObjects", "returnDetails", "joinArrays", "postProcess", "interpolation"];
    const useOptionsReplaceForData = options.replace && !isString(options.replace);
    let data2 = useOptionsReplaceForData ? options.replace : options;
    if (useOptionsReplaceForData && typeof options.count !== "undefined") {
      data2 = {
        ...data2,
        count: options.count
      };
    }
    if (this.options.interpolation.defaultVariables) {
      data2 = {
        ...this.options.interpolation.defaultVariables,
        ...data2
      };
    }
    if (!useOptionsReplaceForData) {
      data2 = {
        ...data2
      };
      for (const key of optionsKeys) {
        delete data2[key];
      }
    }
    return data2;
  }
  static hasDefaultValue(options) {
    const prefix = "defaultValue";
    for (const option in options) {
      if (Object.prototype.hasOwnProperty.call(options, option) && option.startsWith(prefix) && void 0 !== options[option]) {
        return true;
      }
    }
    return false;
  }
};
var LanguageUtil = class {
  constructor(options) {
    this.options = options;
    this.supportedLngs = this.options.supportedLngs || false;
    this.logger = baseLogger.create("languageUtils");
    this.resolveHierarchyCache = {};
  }
  clearCache() {
    this.resolveHierarchyCache = {};
  }
  getScriptPartFromCode(code) {
    code = getCleanedCode(code);
    if (!code || !code.includes("-")) return null;
    const p = code.split("-");
    if (p.length === 2) return null;
    p.pop();
    if (p[p.length - 1].toLowerCase() === "x") return null;
    return this.formatLanguageCode(p.join("-"));
  }
  getLanguagePartFromCode(code) {
    code = getCleanedCode(code);
    if (!code || !code.includes("-")) return code;
    const p = code.split("-");
    return this.formatLanguageCode(p[0]);
  }
  formatLanguageCode(code) {
    if (isString(code) && code.includes("-")) {
      let formattedCode;
      try {
        formattedCode = Intl.getCanonicalLocales(code)[0];
      } catch (e) {
      }
      if (formattedCode && this.options.lowerCaseLng) {
        formattedCode = formattedCode.toLowerCase();
      }
      if (formattedCode) return formattedCode;
      if (this.options.lowerCaseLng) {
        return code.toLowerCase();
      }
      return code;
    }
    const formatted = this.options.cleanCode || this.options.lowerCaseLng ? code.toLowerCase() : code;
    if (this.logger.debug && isString(code)) this.deprecateBareCode(code, formatted);
    return formatted;
  }
  deprecateBareCode(code, formatted) {
    let canonical;
    try {
      canonical = Intl.getCanonicalLocales(code)[0];
    } catch (e) {
      return;
    }
    let v27 = canonical.toLowerCase() === code.toLowerCase() ? canonical : code.toLowerCase();
    if (this.options.lowerCaseLng) v27 = v27.toLowerCase();
    if (v27 === formatted) return;
    this.logger.once(code, "deprecate", `language code '${code}' is used as '${formatted}'; i18next v27 gives it the canonical casing '${v27}', use '${v27}' in lng, fallbackLng, supportedLngs and the resources`);
  }
  isSupportedCode(code) {
    if (this.options.load === "languageOnly" || this.options.nonExplicitSupportedLngs) {
      code = this.getLanguagePartFromCode(code);
    }
    return !this.supportedLngs || !this.supportedLngs.length || this.supportedLngs.includes(code);
  }
  getBestMatchFromCodes(codes) {
    if (!codes) return null;
    let found;
    codes.forEach((code) => {
      if (found) return;
      const cleanedLng = this.formatLanguageCode(code);
      if (!this.options.supportedLngs || this.isSupportedCode(cleanedLng)) found = cleanedLng;
    });
    if (!found && this.options.supportedLngs) {
      codes.forEach((code) => {
        if (found) return;
        const lngScOnly = this.getScriptPartFromCode(code);
        if (this.isSupportedCode(lngScOnly)) return found = lngScOnly;
        const lngOnly = this.getLanguagePartFromCode(code);
        if (this.isSupportedCode(lngOnly)) return found = lngOnly;
        found = this.options.supportedLngs.find((supportedLng) => {
          if (supportedLng === lngOnly) return true;
          if (!supportedLng.includes("-") && !lngOnly.includes("-")) return false;
          if (supportedLng.includes("-") && !lngOnly.includes("-") && supportedLng.slice(0, supportedLng.indexOf("-")) === lngOnly) return true;
          return false;
        });
      });
    }
    if (!found) found = this.getFallbackCodes(this.options.fallbackLng)[0];
    return found;
  }
  getFallbackCodes(fallbacks, code) {
    if (!fallbacks) return [];
    if (typeof fallbacks === "function") fallbacks = fallbacks(code);
    if (isString(fallbacks)) fallbacks = [fallbacks];
    if (Array.isArray(fallbacks)) return fallbacks;
    if (!code) return fallbacks.default || [];
    let found = fallbacks[code];
    if (!found) found = fallbacks[this.getScriptPartFromCode(code)];
    if (!found) found = fallbacks[this.formatLanguageCode(code)];
    if (!found) found = fallbacks[this.getLanguagePartFromCode(code)];
    if (!found) found = fallbacks.default;
    return found || [];
  }
  toResolveHierarchy(code, fallbackCode) {
    const fallbackLng = this.options.fallbackLng;
    const fallbackLngKey = Array.isArray(fallbackLng) ? fallbackLng.join("|") : fallbackLng;
    if (fallbackLngKey !== this._cachedFallbackLng) {
      this.resolveHierarchyCache = {};
      this._cachedFallbackLng = fallbackLngKey;
    }
    const hasCacheableFallback = fallbackCode === void 0 || fallbackCode === false || isString(fallbackCode);
    const usesUncacheableOptionsFallback = fallbackCode === void 0 && typeof this.options.fallbackLng === "function";
    const cacheable = isString(code) && hasCacheableFallback && !usesUncacheableOptionsFallback;
    let cacheKey = null;
    if (cacheable) {
      let fallbackCacheKey;
      if (fallbackCode === void 0) fallbackCacheKey = "undefined";
      else if (fallbackCode === false) fallbackCacheKey = "boolean:false";
      else fallbackCacheKey = `string:${fallbackCode}`;
      cacheKey = `${code.length}:${code}|${fallbackCacheKey}`;
    }
    if (cacheKey !== null) {
      const cached = this.resolveHierarchyCache[cacheKey];
      if (cached !== void 0) return cached.slice();
    }
    const fallbackCodes = this.getFallbackCodes((fallbackCode === false ? [] : fallbackCode) || this.options.fallbackLng || [], code);
    const codes = [];
    const addCode = (c) => {
      if (!c) return;
      if (this.isSupportedCode(c)) {
        codes.push(c);
      } else {
        this.logger.warn(`rejecting language code not found in supportedLngs: ${c}`);
      }
    };
    if (isString(code) && (code.includes("-") || code.includes("_"))) {
      if (this.options.load !== "languageOnly") addCode(this.formatLanguageCode(code));
      if (this.options.load !== "languageOnly" && this.options.load !== "currentOnly") addCode(this.getScriptPartFromCode(code));
      if (this.options.load !== "currentOnly") addCode(this.getLanguagePartFromCode(code));
    } else if (isString(code)) {
      addCode(this.formatLanguageCode(code));
    }
    fallbackCodes.forEach((fc) => {
      const formattedFc = this.formatLanguageCode(fc);
      if (!codes.includes(formattedFc)) addCode(formattedFc);
    });
    if (cacheKey !== null) {
      this.resolveHierarchyCache[cacheKey] = codes;
      return codes.slice();
    }
    return codes;
  }
};
var suffixesOrder = {
  zero: 0,
  one: 1,
  two: 2,
  few: 3,
  many: 4,
  other: 5
};
var dummyRule = {
  select: (count) => count === 1 ? "one" : "other",
  resolvedOptions: () => ({
    pluralCategories: ["one", "other"]
  })
};
var PluralResolver = class {
  constructor(languageUtils, options = {}) {
    this.languageUtils = languageUtils;
    this.options = options;
    this.logger = baseLogger.create("pluralResolver");
    this.pluralRulesCache = {};
  }
  clearCache() {
    this.pluralRulesCache = {};
  }
  getRule(code, options = {}) {
    const cleanedCode = getCleanedCode(code === "dev" ? "en" : code);
    const type = options.ordinal ? "ordinal" : "cardinal";
    const cacheKey = JSON.stringify({
      cleanedCode,
      type
    });
    if (cacheKey in this.pluralRulesCache) {
      return this.pluralRulesCache[cacheKey];
    }
    let rule;
    try {
      rule = new Intl.PluralRules(cleanedCode, {
        type
      });
    } catch (err) {
      if (typeof Intl === "undefined") {
        this.logger.error("No Intl support, please use an Intl polyfill!");
        return dummyRule;
      }
      if (!code.match(/-|_/)) return dummyRule;
      const lngPart = this.languageUtils.getLanguagePartFromCode(code);
      rule = this.getRule(lngPart, options);
    }
    this.pluralRulesCache[cacheKey] = rule;
    return rule;
  }
  needsPlural(code, options = {}) {
    let rule = this.getRule(code, options);
    if (!rule) rule = this.getRule("dev", options);
    return rule?.resolvedOptions().pluralCategories.length > 1;
  }
  getPluralFormsOfKey(code, key, options = {}) {
    return this.getSuffixes(code, options).map((suffix) => `${key}${suffix}`);
  }
  getSuffixes(code, options = {}) {
    let rule = this.getRule(code, options);
    if (!rule) rule = this.getRule("dev", options);
    if (!rule) return [];
    return rule.resolvedOptions().pluralCategories.sort((pluralCategory1, pluralCategory2) => suffixesOrder[pluralCategory1] - suffixesOrder[pluralCategory2]).map((pluralCategory) => `${this.options.prepend}${options.ordinal ? `ordinal${this.options.prepend}` : ""}${pluralCategory}`);
  }
  getSuffix(code, count, options = {}) {
    const rule = this.getRule(code, options);
    if (rule) {
      return `${this.options.prepend}${options.ordinal ? `ordinal${this.options.prepend}` : ""}${rule.select(count)}`;
    }
    this.logger.warn(`no plural rule found for: ${code}`);
    return this.getSuffix("dev", count, options);
  }
};
var deepFindWithDefaults = (data2, defaultData, key, keySeparator = ".", ignoreJSONStructure = true) => {
  let path = getPathWithDefaults(data2, defaultData, key);
  if (path == null && ignoreJSONStructure && isString(key)) {
    path = deepFind(data2, key, keySeparator);
    if (path === void 0) path = deepFind(defaultData, key, keySeparator);
  }
  return path;
};
var Interpolator = class {
  constructor(options = {}) {
    this.logger = baseLogger.create("interpolator");
    this.options = options;
    this.format = options?.interpolation?.format || ((value) => value);
    this.init(options);
  }
  init(options = {}) {
    if (!options.interpolation) options.interpolation = {
      escapeValue: true
    };
    const {
      escape: escape$1,
      escapeValue,
      useRawValueToEscape,
      prefix,
      prefixEscaped,
      suffix,
      suffixEscaped,
      formatSeparator,
      unescapeSuffix,
      unescapePrefix,
      nestingPrefix,
      nestingPrefixEscaped,
      nestingSuffix,
      nestingSuffixEscaped,
      nestingOptionsSeparator,
      maxReplaces,
      alwaysFormat
    } = options.interpolation;
    if (prefixEscaped || suffixEscaped || nestingPrefixEscaped || nestingSuffixEscaped) {
      const names = Object.entries({
        prefixEscaped,
        suffixEscaped,
        nestingPrefixEscaped,
        nestingSuffixEscaped
      }).filter(([, v]) => v).map(([k]) => k);
      this.logger.once(names.join(), "deprecate", `interpolation.${names.join(", interpolation.")}: the regex-escaped delimiter options are removed in v27; pass the literal delimiters as prefix, suffix, nestingPrefix and nestingSuffix`);
    }
    this.escape = escape$1 !== void 0 ? escape$1 : escape;
    this.escapeValue = escapeValue !== void 0 ? escapeValue : true;
    this.useRawValueToEscape = useRawValueToEscape !== void 0 ? useRawValueToEscape : false;
    this.prefix = prefix ? regexEscape(prefix) : prefixEscaped || "{{";
    this.suffix = suffix ? regexEscape(suffix) : suffixEscaped || "}}";
    this.formatSeparator = formatSeparator || ",";
    this.unescapePrefix = unescapeSuffix ? "" : unescapePrefix ? regexEscape(unescapePrefix) : "-";
    this.unescapeSuffix = this.unescapePrefix ? "" : unescapeSuffix ? regexEscape(unescapeSuffix) : "";
    this.nestingPrefix = nestingPrefix ? regexEscape(nestingPrefix) : nestingPrefixEscaped || regexEscape("$t(");
    this.nestingSuffix = nestingSuffix ? regexEscape(nestingSuffix) : nestingSuffixEscaped || regexEscape(")");
    this.nestingOptionsSeparator = nestingOptionsSeparator || ",";
    this.maxReplaces = maxReplaces || 1e3;
    this.alwaysFormat = alwaysFormat !== void 0 ? alwaysFormat : false;
    this.resetRegExp();
  }
  reset() {
    if (this.options) this.init(this.options);
  }
  resetRegExp() {
    const getOrResetRegExp = (existingRegExp, pattern) => {
      if (existingRegExp?.source === pattern) {
        existingRegExp.lastIndex = 0;
        return existingRegExp;
      }
      return new RegExp(pattern, "g");
    };
    this.regexp = getOrResetRegExp(this.regexp, `${this.prefix}(.+?)${this.suffix}`);
    this.regexpUnescape = getOrResetRegExp(this.regexpUnescape, `${this.prefix}${this.unescapePrefix}(.+?)${this.unescapeSuffix}${this.suffix}`);
    this.nestingRegexp = getOrResetRegExp(this.nestingRegexp, `${this.nestingPrefix}((?:[^()"']|"[^"]*"|'[^']*'|\\((?:[^()"']|"[^"]*"|'[^']*')*\\))*?)${this.nestingSuffix}`);
  }
  interpolate(str, data2, lng, options) {
    let match;
    let value;
    let replaces;
    const original = str;
    const defaultData = this.options && this.options.interpolation && this.options.interpolation.defaultVariables || {};
    const handleFormat = (key) => {
      if (!key.includes(this.formatSeparator)) {
        const path = deepFindWithDefaults(data2, defaultData, key, this.options.keySeparator, this.options.ignoreJSONStructure);
        return this.alwaysFormat ? this.format(path, void 0, lng, {
          ...options,
          ...data2,
          interpolationkey: key
        }) : path;
      }
      const p = key.split(this.formatSeparator);
      const k = p.shift().trim();
      const f = p.join(this.formatSeparator).trim();
      return this.format(deepFindWithDefaults(data2, defaultData, k, this.options.keySeparator, this.options.ignoreJSONStructure), f, lng, {
        ...options,
        ...data2,
        interpolationkey: k
      });
    };
    this.resetRegExp();
    if (!this.escapeValue && typeof str === "string" && /\$t\([^)]*\{[^}]*\{\{/.test(str)) {
      this.logger.warn("nesting options string contains interpolated variables with escapeValue: false — if any of those values are attacker-controlled they can inject additional nesting options (e.g. redirect lng/ns). Sanitise untrusted input before passing it to t(), or keep escapeValue: true.");
    }
    const missingInterpolationHandler = options?.missingInterpolationHandler || this.options.missingInterpolationHandler;
    const skipOnVariables = options?.interpolation?.skipOnVariables !== void 0 ? options.interpolation.skipOnVariables : this.options.interpolation.skipOnVariables;
    const todos = [{
      regex: this.regexpUnescape,
      safeValue: (val) => val
    }, {
      regex: this.regexp,
      safeValue: (val) => {
        if (!this.escapeValue) return val;
        if (this.escape === escape && this.options?.interpolation?.escapeValue !== false && isString(val) && val.includes("/")) {
          this.logger.once("/", "deprecate", "escapeValue renders '/' in a value as '&#x2F;' today; from v27 the default escape leaves '/' as it is");
        }
        return this.escape(val);
      }
    }];
    const unescapedValues = [];
    let shift = 0;
    todos.forEach((todo) => {
      replaces = 0;
      while (match = todo.regex.exec(str)) {
        const at = match.index - shift;
        const written = unescapedValues.find(([start, end]) => at >= start && at < end);
        if (written) {
          todo.regex.lastIndex = written[1] + shift;
          continue;
        }
        const matchedVar = match[1].trim();
        value = handleFormat(matchedVar);
        if (value === void 0) {
          if (typeof missingInterpolationHandler === "function") {
            const temp = missingInterpolationHandler(str, match, options);
            value = isString(temp) ? temp : "";
          } else if (options && Object.prototype.hasOwnProperty.call(options, matchedVar)) {
            value = "";
          } else if (skipOnVariables) {
            if (this.logger.debug) {
              this.logger.once(`${original}\0${match[0]}`, "warn", `missed to pass in variable ${matchedVar} for interpolating ${original}`);
            }
            value = match[0];
            continue;
          } else {
            this.logger.warn(`missed to pass in variable ${matchedVar} for interpolating ${str}`);
            value = "";
          }
        } else if (!isString(value) && !this.useRawValueToEscape) {
          value = makeString(value);
        }
        const safeValue = makeString(todo.safeValue(value));
        str = str.slice(0, match.index) + safeValue + str.slice(match.index + match[0].length);
        if (skipOnVariables) {
          if (todo.regex === this.regexpUnescape) {
            unescapedValues.push([match.index, match.index + safeValue.length]);
          } else {
            shift += safeValue.length - match[0].length;
          }
          todo.regex.lastIndex += safeValue.length;
          todo.regex.lastIndex -= match[0].length;
        } else {
          todo.regex.lastIndex = 0;
        }
        replaces++;
        if (replaces >= this.maxReplaces) {
          break;
        }
      }
    });
    return str;
  }
  nest(str, fc, options = {}) {
    let match;
    let value;
    let clonedOptions;
    const handleHasOptions = (key, inheritedOptions) => {
      const sep = this.nestingOptionsSeparator;
      if (!key.includes(sep)) return key;
      const c = key.split(new RegExp(`${regexEscape(sep)}[ ]*{`));
      let optionsString = `{${c[1]}`;
      key = c[0];
      optionsString = this.interpolate(optionsString, clonedOptions);
      const matchedSingleQuotes = optionsString.match(/'/g);
      const matchedDoubleQuotes = optionsString.match(/"/g);
      if ((matchedSingleQuotes?.length ?? 0) % 2 === 0 && !matchedDoubleQuotes || (matchedDoubleQuotes?.length ?? 0) % 2 !== 0) {
        optionsString = optionsString.replace(/'/g, '"');
      }
      try {
        clonedOptions = JSON.parse(optionsString);
        if (inheritedOptions) clonedOptions = {
          ...inheritedOptions,
          ...clonedOptions
        };
      } catch (e) {
        this.logger.warn(`failed parsing options string in nesting for key ${key}`, e);
        return `${key}${sep}${optionsString}`;
      }
      if (clonedOptions.defaultValue && clonedOptions.defaultValue.includes(this.prefix)) delete clonedOptions.defaultValue;
      return key;
    };
    const nestingRegexp = new RegExp(this.nestingRegexp);
    let out = "";
    let lastEnd = 0;
    while (match = nestingRegexp.exec(str)) {
      let formatters = [];
      clonedOptions = {
        ...options
      };
      clonedOptions = clonedOptions.replace && !isString(clonedOptions.replace) ? clonedOptions.replace : clonedOptions;
      clonedOptions.applyPostProcessor = false;
      delete clonedOptions.defaultValue;
      const keyEndIndex = /{.*}/s.test(match[1]) ? match[1].lastIndexOf("}") + 1 : match[1].indexOf(this.formatSeparator);
      if (keyEndIndex !== -1) {
        formatters = match[1].slice(keyEndIndex).split(this.formatSeparator).map((elem) => elem.trim()).filter(Boolean);
        match[1] = match[1].slice(0, keyEndIndex);
      }
      value = fc(handleHasOptions.call(this, match[1].trim(), clonedOptions), clonedOptions);
      if (value && match[0] === str && !isString(value)) return value;
      if (!isString(value)) value = makeString(value);
      if (!value) {
        this.logger.warn(`missed to resolve ${match[1]} for nesting ${str}`);
        value = "";
      }
      if (formatters.length) {
        value = formatters.reduce((v, f) => this.format(v, f, options.lng, {
          ...options,
          interpolationkey: match[1].trim()
        }), value.trim());
      }
      out += str.slice(lastEnd, match.index) + makeString(value);
      lastEnd = nestingRegexp.lastIndex;
      this.regexp.lastIndex = 0;
    }
    return lastEnd ? out + str.slice(lastEnd) : str;
  }
};
var parseFormatStr = (formatStr) => {
  let formatName = formatStr.toLowerCase().trim();
  const formatOptions = {};
  if (formatStr.includes("(")) {
    const p = formatStr.split("(");
    formatName = p[0].toLowerCase().trim();
    const optStr = p[1].slice(0, -1);
    if (formatName === "currency" && !optStr.includes(":")) {
      if (!formatOptions.currency) formatOptions.currency = optStr.trim();
    } else if (formatName === "relativetime" && !optStr.includes(":")) {
      if (!formatOptions.range) formatOptions.range = optStr.trim();
    } else {
      const opts = optStr.split(";");
      opts.forEach((opt) => {
        if (opt) {
          const [key, ...rest] = opt.split(":");
          const val = rest.join(":").trim().replace(/^'+|'+$/g, "");
          const trimmedKey = key.trim();
          if (!formatOptions[trimmedKey]) formatOptions[trimmedKey] = val;
          if (val === "false") formatOptions[trimmedKey] = false;
          if (val === "true") formatOptions[trimmedKey] = true;
          if (!isNaN(val)) formatOptions[trimmedKey] = parseInt(val, 10);
        }
      });
    }
  }
  return {
    formatName,
    formatOptions
  };
};
var createCachedFormatter = (fn) => {
  const cache = {};
  return (v, l, o) => {
    let optForCache = o;
    if (o && o.interpolationkey && o.formatParams && o.formatParams[o.interpolationkey] && o[o.interpolationkey]) {
      optForCache = {
        ...optForCache,
        [o.interpolationkey]: void 0
      };
    }
    let key;
    try {
      key = l + JSON.stringify(optForCache);
    } catch (e) {
      return fn(getCleanedCode(l), o)(v);
    }
    let frm = cache[key];
    if (!frm) {
      frm = fn(getCleanedCode(l), o);
      cache[key] = frm;
    }
    return frm(v);
  };
};
var createNonCachedFormatter = (fn) => (v, l, o) => fn(getCleanedCode(l), o)(v);
var Formatter = class {
  constructor(options = {}) {
    this.logger = baseLogger.create("formatter");
    this.options = options;
    this.init(options);
  }
  init(services, options = {
    interpolation: {}
  }) {
    this.formatSeparator = options.interpolation.formatSeparator || ",";
    const cf = options.cacheInBuiltFormats ? createCachedFormatter : createNonCachedFormatter;
    this.formats = {
      number: cf((lng, opt) => {
        const formatter = new Intl.NumberFormat(lng, {
          ...opt
        });
        return (val) => formatter.format(val);
      }),
      currency: cf((lng, opt) => {
        const formatter = new Intl.NumberFormat(lng, {
          ...opt,
          style: "currency"
        });
        return (val) => formatter.format(val);
      }),
      datetime: cf((lng, opt) => {
        const formatter = new Intl.DateTimeFormat(lng, {
          ...opt
        });
        return (val) => formatter.format(val);
      }),
      relativetime: cf((lng, opt) => {
        const formatter = new Intl.RelativeTimeFormat(lng, {
          ...opt
        });
        return (val) => formatter.format(val, opt.range || "day");
      }),
      list: cf((lng, opt) => {
        const formatter = new Intl.ListFormat(lng, {
          ...opt
        });
        return (val) => formatter.format(val);
      })
    };
  }
  add(name, fc) {
    this.formats[name.toLowerCase().trim()] = fc;
  }
  addCached(name, fc) {
    this.formats[name.toLowerCase().trim()] = createCachedFormatter(fc);
  }
  format(value, format2, lng, options = {}) {
    if (!format2) return value;
    if (value == null) return value;
    const rawFormats = format2.split(this.formatSeparator);
    const formats = [];
    for (let i = 0; i < rawFormats.length; i++) {
      let f = rawFormats[i];
      while (f.indexOf("(") > -1 && !f.includes(")") && i + 1 < rawFormats.length) {
        f = `${f}${this.formatSeparator}${rawFormats[++i]}`;
      }
      formats.push(f);
    }
    const result = formats.reduce((mem, f) => {
      const {
        formatName,
        formatOptions
      } = parseFormatStr(f);
      if (this.formats[formatName]) {
        let formatted = mem;
        try {
          const valOptions = options?.formatParams?.[options.interpolationkey] || {};
          const l = valOptions.locale || valOptions.lng || options.locale || options.lng || lng;
          formatted = this.formats[formatName](mem, l, {
            ...formatOptions,
            ...options,
            ...valOptions
          });
        } catch (error2) {
          this.logger.warn(error2);
        }
        return formatted;
      } else {
        this.logger.warn(`there was no format function for ${formatName}`);
      }
      return mem;
    }, value);
    return result;
  }
};
var removePending = (q, name) => {
  if (q.pending[name] !== void 0) {
    delete q.pending[name];
    q.pendingCount--;
  }
};
var Connector = class extends EventEmitter {
  constructor(backend, store, services, options = {}) {
    super();
    this.backend = backend;
    this.store = store;
    this.services = services;
    this.languageUtils = services.languageUtils;
    this.options = options;
    this.logger = baseLogger.create("backendConnector");
    this.waitingReads = [];
    this.maxParallelReads = options.maxParallelReads || 10;
    this.readingCalls = 0;
    this.maxRetries = options.maxRetries >= 0 ? options.maxRetries : 5;
    this.retryTimeout = options.retryTimeout >= 1 ? options.retryTimeout : 350;
    this.state = {};
    this.queue = [];
    this.backend?.init?.(services, options.backend, options);
    this.callbackApi = callbackApiOf(this.backend);
    if (this.backend && this.callbackApi === void 0 && (this.backend.read || this.backend.create)) {
      this.logger.deprecate("backend: set callbackApi to declare the calling convention (true: read(language, namespace, callback) and create(languages, namespace, key, fallbackValue, callback, options); false: both return a promise or a value); guessing it from the number of parameters is deprecated");
    }
  }
  queueLoad(languages, namespaces, options, callback) {
    const toLoad = {};
    const pending = {};
    const toLoadLanguages = {};
    const toLoadNamespaces = {};
    languages.forEach((lng) => {
      let hasAllNamespaces = true;
      namespaces.forEach((ns) => {
        const name = `${lng}|${ns}`;
        if (!options.reload && this.store.hasResourceBundle(lng, ns)) {
          this.state[name] = 2;
        } else if (!options.reload && this.state[name] < 0) ;
        else if (this.state[name] === 1) {
          if (pending[name] === void 0) pending[name] = true;
        } else {
          this.state[name] = 1;
          hasAllNamespaces = false;
          if (pending[name] === void 0) pending[name] = true;
          if (toLoad[name] === void 0) toLoad[name] = true;
          if (toLoadNamespaces[ns] === void 0) toLoadNamespaces[ns] = true;
        }
      });
      if (!hasAllNamespaces) toLoadLanguages[lng] = true;
    });
    if (Object.keys(toLoad).length || Object.keys(pending).length) {
      this.queue.push({
        pending,
        pendingCount: Object.keys(pending).length,
        loaded: {},
        errors: [],
        callback
      });
    }
    return {
      toLoad: Object.keys(toLoad),
      pending: Object.keys(pending),
      toLoadLanguages: Object.keys(toLoadLanguages),
      toLoadNamespaces: Object.keys(toLoadNamespaces)
    };
  }
  loaded(name, err, data2) {
    const s = name.split("|");
    const lng = s[0];
    const ns = s[1];
    if (err) this.emit("failedLoading", lng, ns, err);
    if (!err && data2) {
      this.store.addResourceBundle(lng, ns, data2, void 0, void 0, {
        skipCopy: true
      });
    }
    this.state[name] = err ? -1 : 2;
    if (err && data2) this.state[name] = 0;
    const loaded = {};
    this.queue.forEach((q) => {
      pushPath(q.loaded, [lng], ns);
      removePending(q, name);
      if (err) q.errors.push(err);
      if (q.pendingCount === 0 && !q.done) {
        Object.keys(q.loaded).forEach((l) => {
          if (!loaded[l]) loaded[l] = {};
          const loadedKeys = q.loaded[l];
          if (loadedKeys.length) {
            loadedKeys.forEach((n) => {
              if (loaded[l][n] === void 0) loaded[l][n] = true;
            });
          }
        });
        q.done = true;
        if (q.errors.length) {
          q.callback(q.errors);
        } else {
          q.callback();
        }
      }
    });
    this.emit("loaded", loaded);
    this.queue = this.queue.filter((q) => !q.done);
  }
  read(lng, ns, fcName, tried = 0, wait = this.retryTimeout, callback) {
    if (!lng.length) return callback(null, {});
    if (this.readingCalls >= this.maxParallelReads) {
      this.waitingReads.push({
        lng,
        ns,
        fcName,
        tried,
        wait,
        callback
      });
      return;
    }
    this.readingCalls++;
    const resolver = (err, data2) => {
      this.readingCalls--;
      if (this.waitingReads.length > 0) {
        const next = this.waitingReads.shift();
        this.read(next.lng, next.ns, next.fcName, next.tried, next.wait, next.callback);
      }
      if (err && data2 && tried < this.maxRetries) {
        setTimeout(() => {
          this.read(lng, ns, fcName, tried + 1, wait * 2, callback);
        }, wait);
        return;
      }
      callback(err, data2);
    };
    const fc = this.backend[fcName].bind(this.backend);
    if (this.callbackApi === false || this.callbackApi === void 0 && fc.length === 2) {
      try {
        const r = fc(lng, ns);
        if (r && typeof r.then === "function") {
          r.then((data2) => resolver(null, data2)).catch(resolver);
        } else {
          resolver(null, r);
        }
      } catch (err) {
        resolver(err);
      }
      return;
    }
    return fc(lng, ns, resolver);
  }
  prepareLoading(languages, namespaces, options = {}, callback) {
    if (!this.backend) {
      this.logger.warn("No backend was added via i18next.use. Will not load resources.");
      return callback && callback();
    }
    if (isString(languages)) languages = this.languageUtils.toResolveHierarchy(languages);
    if (isString(namespaces)) namespaces = [namespaces];
    const toLoad = this.queueLoad(languages, namespaces, options, callback);
    if (!toLoad.toLoad.length) {
      if (!toLoad.pending.length) callback();
      return null;
    }
    toLoad.toLoad.forEach((name) => {
      this.loadOne(name);
    });
  }
  load(languages, namespaces, callback) {
    this.prepareLoading(languages, namespaces, {}, callback);
  }
  reload(languages, namespaces, callback) {
    this.prepareLoading(languages, namespaces, {
      reload: true
    }, callback);
  }
  noticeDevFallback(lng) {
    if (lng !== "dev" || !this.devIsDefaultFallback) return;
    this.logger.once("dev", "warn", "language 'dev' is requested because fallbackLng is not set (its default is ['dev']); i18next v27 defaults to fallbackLng: false and loads and saves missing keys in the requested language instead. Set fallbackLng to your source language, or to 'dev' to keep this behavior");
  }
  loadOne(name, prefix = "") {
    const s = name.split("|");
    const lng = s[0];
    const ns = s[1];
    this.noticeDevFallback(lng);
    this.read(lng, ns, "read", void 0, void 0, (err, data2) => {
      if (err) this.logger.warn(`${prefix}loading namespace ${ns} for language ${lng} failed`, err);
      if (!err && data2) this.logger.log(`${prefix}loaded namespace ${ns} for language ${lng}`, data2);
      this.loaded(name, err, data2);
    });
  }
  saveMissing(languages, namespace, key, fallbackValue, isUpdate, options = {}, clb = () => {
  }, hasLoadedNamespace2 = this.newestCloneHasLoadedNamespace || this.services?.utils?.hasLoadedNamespace) {
    if (hasLoadedNamespace2 && !hasLoadedNamespace2(namespace)) {
      this.logger.warn(`did not save key "${key}" as the namespace "${namespace}" was not yet loaded`, "This means something IS WRONG in your setup. You access the t function before i18next.init / i18next.loadNamespace / i18next.changeLanguage was done. Wait for the callback or Promise to resolve before accessing it!!!");
      return;
    }
    if (key === void 0 || key === null || key === "") return;
    if (this.backend?.create) {
      languages?.forEach?.((l) => this.noticeDevFallback(l));
      const opts = {
        ...options,
        isUpdate
      };
      const fc = this.backend.create.bind(this.backend);
      if (this.callbackApi === false || this.callbackApi === void 0 && fc.length < 6) {
        try {
          let r;
          if (this.callbackApi === false || fc.length === 5) {
            r = fc(languages, namespace, key, fallbackValue, opts);
          } else {
            r = fc(languages, namespace, key, fallbackValue);
          }
          if (r && typeof r.then === "function") {
            r.then((data2) => clb(null, data2)).catch(clb);
          } else {
            clb(null, r);
          }
        } catch (err) {
          clb(err);
        }
      } else {
        fc(languages, namespace, key, fallbackValue, clb, opts);
      }
    }
    if (!languages || !languages[0]) return;
    this.store.addResource(languages[0], namespace, key, fallbackValue);
  }
};
var get = () => ({
  debug: false,
  initAsync: true,
  ns: ["translation"],
  defaultNS: ["translation"],
  fallbackLng: ["dev"],
  fallbackNS: false,
  supportedLngs: false,
  nonExplicitSupportedLngs: false,
  load: "all",
  preload: false,
  keySeparator: ".",
  nsSeparator: ":",
  pluralSeparator: "_",
  contextSeparator: "_",
  enableSelector: false,
  partialBundledLanguages: false,
  saveMissing: false,
  updateMissing: false,
  saveMissingTo: "fallback",
  saveMissingPlurals: true,
  missingKeyHandler: false,
  missingInterpolationHandler: false,
  postProcess: false,
  postProcessPassResolved: false,
  returnNull: false,
  returnEmptyString: true,
  returnObjects: false,
  joinArrays: false,
  returnedObjectHandler: false,
  parseMissingKeyHandler: false,
  appendNamespaceToMissingKey: false,
  appendNamespaceToCIMode: false,
  overloadTranslationOptionHandler: (args) => {
    let ret = {};
    if (typeof args[1] === "object") ret = args[1];
    if (isString(args[1])) ret.defaultValue = args[1];
    if (isString(args[2])) ret.tDescription = args[2];
    if (typeof args[2] === "object" || typeof args[3] === "object") {
      const options = args[3] || args[2];
      Object.keys(options).forEach((key) => {
        ret[key] = options[key];
      });
    }
    return ret;
  },
  interpolation: {
    escapeValue: true,
    prefix: "{{",
    suffix: "}}",
    formatSeparator: ",",
    unescapePrefix: "-",
    nestingPrefix: "$t(",
    nestingSuffix: ")",
    nestingOptionsSeparator: ",",
    maxReplaces: 1e3,
    skipOnVariables: true
  },
  cacheInBuiltFormats: true
});
var transformOptions = (options) => {
  if (isString(options.ns)) options.ns = [options.ns];
  if (isString(options.fallbackLng)) options.fallbackLng = [options.fallbackLng];
  if (isString(options.fallbackNS)) options.fallbackNS = [options.fallbackNS];
  if (options.supportedLngs && !options.supportedLngs.includes("cimode")) {
    options.supportedLngs = options.supportedLngs.concat(["cimode"]);
  }
  return options;
};
var noop = () => {
};
var loggerOwner;
var bindMemberFunctions = (inst) => {
  const mems = Object.getOwnPropertyNames(Object.getPrototypeOf(inst));
  mems.forEach((mem) => {
    if (typeof inst[mem] === "function") {
      inst[mem] = inst[mem].bind(inst);
    }
  });
};
var I18n = class _I18n extends EventEmitter {
  constructor(options = {}, callback) {
    super();
    this.options = transformOptions(options);
    this.services = {
      ownPostProcessors: /* @__PURE__ */ new Set()
    };
    this.logger = baseLogger;
    this.modules = {
      external: []
    };
    bindMemberFunctions(this);
    if (callback && !this.isInitialized && !options.isClone) {
      if (!this.options.initAsync) {
        this.init(options, callback);
        return this;
      }
      setTimeout(() => {
        this.init(options, callback);
      }, 0);
    }
  }
  init(options = {}, callback) {
    this.isInitializing = true;
    if (typeof options === "function") {
      callback = options;
      options = {};
    }
    if (options.defaultNS == null && options.ns) {
      if (isString(options.ns)) {
        options.defaultNS = options.ns;
      } else if (!options.ns.includes("translation")) {
        options.defaultNS = options.ns[0];
      }
    }
    const fallbackLngIsDefault = options.fallbackLng === void 0 && this.options.fallbackLng === void 0;
    const defOpts = get();
    this.options = {
      ...defOpts,
      ...this.options,
      ...transformOptions(options)
    };
    this.options.interpolation = {
      ...defOpts.interpolation,
      ...this.options.interpolation
    };
    if (options.keySeparator !== void 0) {
      this.options.userDefinedKeySeparator = options.keySeparator;
    }
    if (options.nsSeparator !== void 0) {
      this.options.userDefinedNsSeparator = options.nsSeparator;
    }
    if (typeof this.options.overloadTranslationOptionHandler !== "function") {
      this.options.overloadTranslationOptionHandler = defOpts.overloadTranslationOptionHandler;
    }
    const createClassOnDemand = (ClassOrObject) => {
      if (!ClassOrObject) return null;
      if (typeof ClassOrObject === "function") return new ClassOrObject();
      return ClassOrObject;
    };
    if (!this.options.isClone) {
      if (loggerOwner && loggerOwner !== this && loggerOwner.modules.logger !== this.modules.logger) {
        baseLogger.deprecate("init: this init() replaces the logger another i18next instance set with use(), as the logger is shared in v26; from v27 each instance keeps its own logger");
      }
      loggerOwner = this.modules.logger ? this : void 0;
      if (this.modules.logger) {
        baseLogger.init(createClassOnDemand(this.modules.logger), this.options);
      } else {
        baseLogger.init(null, this.options);
      }
      this.pendingWarnings?.forEach((msg) => this.logger.warn(msg));
      this.pendingWarnings = void 0;
      let formatter;
      if (this.modules.formatter) {
        formatter = this.modules.formatter;
      } else {
        formatter = Formatter;
      }
      const lu = new LanguageUtil(this.options);
      this.store = new ResourceStore(this.options.resources, this.options);
      const s = this.services;
      s.logger = baseLogger;
      s.resourceStore = this.store;
      s.languageUtils = lu;
      s.pluralResolver = new PluralResolver(lu, {
        prepend: this.options.pluralSeparator
      });
      if (formatter) {
        s.formatter = createClassOnDemand(formatter);
        if (s.formatter.init) s.formatter.init(s, this.options);
        this.options.interpolation.format = s.formatter.format.bind(s.formatter);
      }
      s.interpolator = new Interpolator(this.options);
      s.utils = {
        hasLoadedNamespace: this.hasLoadedNamespace.bind(this),
        reloadResources: this.reloadResources.bind(this)
      };
      s.backendConnector = new Connector(createClassOnDemand(this.modules.backend), s.resourceStore, s, this.options);
      s.backendConnector.devIsDefaultFallback = fallbackLngIsDefault;
      s.backendConnector.on("*", (event, ...args) => {
        this.emit(event, ...args);
      });
      if (this.modules.languageDetector) {
        s.languageDetector = createClassOnDemand(this.modules.languageDetector);
        if (s.languageDetector.init) s.languageDetector.init(s, this.options.detection, this.options);
        if (s.languageDetector.async && callbackApiOf(s.languageDetector) === void 0) {
          this.logger.deprecate("languageDetector: set callbackApi to declare how the async detect() answers (true: detect(callback); false: detect() returns a promise); guessing it from the number of parameters is deprecated");
        }
      }
      if (this.modules.i18nFormat) {
        s.i18nFormat = createClassOnDemand(this.modules.i18nFormat);
        if (s.i18nFormat.init) s.i18nFormat.init(this);
      }
      this.translator = new Translator(this.services, this.options);
      this.translator.on("*", (event, ...args) => {
        this.emit(event, ...args);
      });
      this.modules.external.forEach((m) => {
        if (m.init) m.init(this);
      });
    }
    this.format = this.options.interpolation.format;
    if (!callback) callback = noop;
    if (this.options.fallbackLng && !this.services.languageDetector && !this.options.lng) {
      const codes = this.services.languageUtils.getFallbackCodes(this.options.fallbackLng);
      if (codes.length > 0 && codes[0] !== "dev") this.options.lng = codes[0];
    }
    if (!this.services.languageDetector && !this.options.lng) {
      this.logger.warn("init: no languageDetector is used and no lng is defined");
    }
    const storeApi = ["getResource", "hasResourceBundle", "getResourceBundle", "getDataByLanguage"];
    storeApi.forEach((fcName) => {
      this[fcName] = (...args) => this.store[fcName](...args);
    });
    const storeApiChained = ["addResource", "addResources", "addResourceBundle", "removeResourceBundle"];
    storeApiChained.forEach((fcName) => {
      this[fcName] = (...args) => {
        this.store[fcName](...args);
        return this;
      };
    });
    const deferred = defer();
    const load = () => {
      const finish = (err, t2) => {
        this.isInitializing = false;
        if (this.isInitialized && !this.initializedStoreOnce) this.logger.warn("init: i18next is already initialized. You should call init just once!");
        this.isInitialized = true;
        if (!this.options.isClone) this.logger.log("initialized", this.options);
        this.emit("initialized", this.options);
        deferred.resolve(t2);
        callback(err, t2);
      };
      if ((this.languages || this.isLanguageChangingTo) && !this.isInitialized) return finish(null, this.t.bind(this));
      this.changeLanguage(this.options.lng, finish);
    };
    if (this.options.resources || !this.options.initAsync) {
      load();
    } else {
      setTimeout(load, 0);
    }
    return deferred;
  }
  loadResources(language, callback = noop) {
    let usedCallback = callback;
    const usedLng = isString(language) ? language : this.language;
    if (typeof language === "function") usedCallback = language;
    if (!this.options.resources || this.options.partialBundledLanguages) {
      if (usedLng?.toLowerCase() === "cimode" && (!this.options.preload || this.options.preload.length === 0)) return usedCallback();
      const toLoad = [];
      const append = (lng) => {
        if (!lng) return;
        if (lng === "cimode") return;
        const lngs = this.services.languageUtils.toResolveHierarchy(lng);
        lngs.forEach((l) => {
          if (l === "cimode") return;
          if (!toLoad.includes(l)) toLoad.push(l);
        });
      };
      if (!usedLng) {
        const fallbacks = this.services.languageUtils.getFallbackCodes(this.options.fallbackLng);
        fallbacks.forEach((l) => append(l));
      } else {
        append(usedLng);
      }
      this.options.preload?.forEach?.((l) => append(l));
      this.services.backendConnector.load(toLoad, this.options.ns, (e) => {
        if (!e && !this.resolvedLanguage && this.language) this.setResolvedLanguage(this.language);
        usedCallback(e);
      });
    } else {
      usedCallback(null);
    }
  }
  reloadResources(lngs, ns, callback) {
    const deferred = defer();
    if (typeof lngs === "function") {
      callback = lngs;
      lngs = void 0;
    }
    if (typeof ns === "function") {
      callback = ns;
      ns = void 0;
    }
    if (!lngs) {
      const requested = Object.keys(this.services.backendConnector.state).map((name) => name.split("|")[0]);
      lngs = [.../* @__PURE__ */ new Set([...this.languages || [], ...requested])].filter((l) => l !== "cimode");
    }
    if (!ns) ns = this.options.ns;
    if (!callback) callback = noop;
    this.services.backendConnector.reload(lngs, ns, (err) => {
      deferred.resolve();
      callback(err);
    });
    return deferred;
  }
  use(module) {
    if (!module) throw new Error("You are passing an undefined module! Please check the object you are passing to i18next.use()");
    if (!module.type) throw new Error("You are passing a wrong module! Please check the object you are passing to i18next.use()");
    const setModule = (type) => {
      if (this.modules[type] && this.modules[type] !== module) {
        const msg = `use: this ${type} replaces the ${type} passed to an earlier use() call; only one ${type} is used per instance`;
        if (this.isInitializing || this.isInitialized) this.logger.warn(msg);
        else (this.pendingWarnings = this.pendingWarnings || []).push(msg);
      }
      this.modules[type] = module;
    };
    if (module.type === "backend") {
      setModule("backend");
    }
    if (module.type === "logger" || module.log && module.warn && module.error) {
      this.modules.logger = module;
    }
    if (module.type === "languageDetector") {
      setModule("languageDetector");
    }
    if (module.type === "i18nFormat") {
      setModule("i18nFormat");
    }
    if (module.type === "postProcessor") {
      postProcessor.addPostProcessor(module);
      this.services.ownPostProcessors?.add(module.name);
    }
    if (module.type === "formatter") {
      setModule("formatter");
    }
    if (module.type === "3rdParty") {
      this.modules.external.push(module);
    }
    return this;
  }
  hydrate(resources, lng) {
    if (this.options.isClone) return this;
    if (!this.services.resourceStore) {
      this.logger.warn("hydrate: call init() first, the instance has no resource store yet");
      return this;
    }
    if (resources && !this.initializedStoreOnce) {
      this.services.resourceStore.data = resources;
      Object.values(resources).forEach((lngResources) => {
        Object.keys(lngResources).forEach((ns) => {
          if (!this.options.ns.includes(ns)) this.options.ns.push(ns);
        });
      });
      this.initializedStoreOnce = true;
      this.isInitialized = true;
    }
    if (lng && !this.initializedLanguageOnce) {
      this.changeLanguage(lng);
      this.initializedLanguageOnce = true;
    }
    return this;
  }
  setResolvedLanguage(l) {
    if (!l || !this.languages) return;
    if (["cimode", "dev"].includes(l)) return;
    for (let li = 0; li < this.languages.length; li++) {
      const lngInLngs = this.languages[li];
      if (["cimode", "dev"].includes(lngInLngs)) continue;
      if (this.store.hasLanguageSomeTranslations(lngInLngs)) {
        this.resolvedLanguage = lngInLngs;
        break;
      }
    }
    if (!this.resolvedLanguage && !this.languages.includes(l) && this.store.hasLanguageSomeTranslations(l)) {
      this.resolvedLanguage = l;
      this.languages.unshift(l);
    }
  }
  changeLanguage(lng, callback) {
    this.isLanguageChangingTo = lng;
    const deferred = defer();
    this.emit("languageChanging", lng);
    const setLngProps = (l) => {
      this.language = l;
      this.languages = this.services.languageUtils.toResolveHierarchy(l);
      this.resolvedLanguage = void 0;
      this.setResolvedLanguage(l);
    };
    const done = (err, l) => {
      if (l) {
        if (this.isLanguageChangingTo === lng) {
          setLngProps(l);
          this.translator.changeLanguage(l);
          this.isLanguageChangingTo = void 0;
          this.emit("languageChanged", l);
          this.logger.log("languageChanged", l);
        }
      } else {
        this.isLanguageChangingTo = void 0;
      }
      deferred.resolve((...args) => this.t(...args));
      if (callback) callback(err, (...args) => this.t(...args));
    };
    const setLng = (lngs) => {
      if (!lng && !lngs && this.services.languageDetector) lngs = [];
      const fl = isString(lngs) ? lngs : lngs && lngs[0];
      const l = this.store.hasLanguageSomeTranslations(fl) ? fl : this.services.languageUtils.getBestMatchFromCodes(isString(lngs) ? [lngs] : lngs);
      if (l && this.logger.debug && !isSafeLanguageCode(l)) {
        const configured = [].concat(this.options.supportedLngs || [], this.services.languageUtils.getFallbackCodes(this.options.fallbackLng, l), this.options.preload || []);
        if (!configured.includes(l) && !Object.prototype.hasOwnProperty.call(this.store.data, l)) {
          this.logger.once(`lng:${l}`, "deprecate", `changeLanguage: the language code '${l.slice(0, 64)}' comes from lng, changeLanguage() or the language detector and is not configured; from v27 such a code is refused unless it has only letters, digits, '-', '_', '@' and '.' (no '..'), at most 128 characters. Set supportedLngs, or check the code before passing it on`);
        }
      }
      if (l) {
        if (!this.language) {
          setLngProps(l);
        }
        if (!this.translator.language) this.translator.changeLanguage(l);
        this.services.languageDetector?.cacheUserLanguage?.(l);
      }
      this.loadResources(l, (err) => {
        done(err, l);
      });
    };
    if (!lng && this.services.languageDetector && !this.services.languageDetector.async) {
      setLng(this.services.languageDetector.detect());
    } else if (!lng && this.services.languageDetector && this.services.languageDetector.async) {
      const callbackApi = callbackApiOf(this.services.languageDetector);
      if (callbackApi === false || callbackApi === void 0 && this.services.languageDetector.detect.length === 0) {
        this.services.languageDetector.detect().then(setLng);
      } else {
        this.services.languageDetector.detect(setLng);
      }
    } else {
      setLng(lng);
    }
    return deferred;
  }
  getFixedT(lng, ns, keyPrefix, fixedOpts) {
    const scopeNs = fixedOpts?.scopeNs;
    const fixedT = (key, opts, ...rest) => {
      let o;
      if (typeof opts !== "object") {
        o = this.options.overloadTranslationOptionHandler([key, opts].concat(rest));
      } else {
        o = {
          ...opts
        };
      }
      o.lng = o.lng || fixedT.lng;
      o.lngs = o.lngs || fixedT.lngs;
      const explicitCallNs = o.ns !== void 0 && o.ns !== null;
      o.ns = o.ns || fixedT.ns;
      if (o.keyPrefix !== "") o.keyPrefix = o.keyPrefix || keyPrefix || fixedT.keyPrefix;
      const selectorOpts = {
        ...this.options,
        ...o
      };
      if (Array.isArray(scopeNs) && !explicitCallNs) selectorOpts.ns = scopeNs;
      if (typeof o.keyPrefix === "function") o.keyPrefix = keysFromSelector(o.keyPrefix, selectorOpts);
      const keySeparator = this.options.keySeparator || ".";
      let resultKey;
      if (o.keyPrefix && Array.isArray(key)) {
        resultKey = key.map((k) => {
          if (typeof k === "function") k = keysFromSelector(k, selectorOpts);
          return `${o.keyPrefix}${keySeparator}${k}`;
        });
      } else {
        if (typeof key === "function") key = keysFromSelector(key, selectorOpts);
        resultKey = o.keyPrefix ? `${o.keyPrefix}${keySeparator}${key}` : key;
      }
      return this.t(resultKey, o);
    };
    if (isString(lng)) {
      fixedT.lng = lng;
    } else {
      fixedT.lngs = lng;
    }
    fixedT.ns = ns;
    fixedT.keyPrefix = keyPrefix;
    return fixedT;
  }
  t(...args) {
    if (!this.translator) {
      this.logger.warn("t: called before init(); returning an empty string");
      return "";
    }
    return this.translator.translate(...args);
  }
  exists(...args) {
    return this.translator?.exists(...args);
  }
  setDefaultNamespace(ns) {
    this.options.defaultNS = ns;
  }
  hasLoadedNamespace(ns, options = {}) {
    if (!this.isInitialized) {
      this.logger.warn("hasLoadedNamespace: i18next was not initialized", this.languages);
      return false;
    }
    if (!this.languages || !this.languages.length) {
      this.logger.warn("hasLoadedNamespace: i18n.languages were undefined or empty", this.languages);
      return false;
    }
    const lng = options.lng || this.resolvedLanguage || this.languages[0];
    const fallbackLng = this.options ? this.options.fallbackLng : false;
    const lastLng = this.languages[this.languages.length - 1];
    if (lng.toLowerCase() === "cimode") return true;
    const loadNotPending = (l, n) => {
      const loadState = this.services.backendConnector.state[`${l}|${n}`];
      return loadState === -1 || loadState === 0 || loadState === 2;
    };
    if (options.precheck) {
      const preResult = options.precheck(this, loadNotPending);
      if (preResult !== void 0) return preResult;
    }
    if (this.hasResourceBundle(lng, ns)) return true;
    if (!this.services.backendConnector.backend || this.options.resources && !this.options.partialBundledLanguages) return true;
    const {
      languageUtils
    } = this.services;
    const loadLng = !options.lng ? lng : languageUtils.isSupportedCode(lng) && languageUtils.toResolveHierarchy(lng, false)[0];
    if ((!loadLng || loadNotPending(loadLng, ns)) && (!fallbackLng || loadNotPending(lastLng, ns))) return true;
    return false;
  }
  loadNamespaces(ns, callback) {
    const deferred = defer();
    if (!this.options.ns) {
      if (callback) callback();
      return Promise.resolve();
    }
    if (isString(ns)) ns = [ns];
    ns.forEach((n) => {
      if (!this.options.ns.includes(n)) this.options.ns.push(n);
    });
    this.loadResources((err) => {
      deferred.resolve();
      if (callback) callback(err);
    });
    return deferred;
  }
  loadLanguages(lngs, callback) {
    const deferred = defer();
    if (isString(lngs)) lngs = [lngs];
    const preloaded = this.options.preload || [];
    const newLngs = lngs.filter((lng) => !preloaded.includes(lng) && this.services.languageUtils.isSupportedCode(lng));
    if (!newLngs.length) {
      if (callback) callback();
      return Promise.resolve();
    }
    this.options.preload = preloaded.concat(newLngs);
    this.loadResources((err) => {
      deferred.resolve();
      if (callback) callback(err);
    });
    return deferred;
  }
  dir(lng) {
    if (!lng) lng = this.resolvedLanguage || (this.languages?.length > 0 ? this.languages[0] : this.language);
    if (!lng) return "ltr";
    try {
      const l = new Intl.Locale(lng);
      if (l && l.getTextInfo) {
        const ti = l.getTextInfo();
        if (ti && ti.direction) return ti.direction;
      }
    } catch (e) {
    }
    const rtlLngs = ["ar", "shu", "sqr", "ssh", "xaa", "yhd", "yud", "aao", "abh", "abv", "acm", "acq", "acw", "acx", "acy", "adf", "ads", "aeb", "aec", "afb", "ajp", "apc", "apd", "arb", "arq", "ars", "ary", "arz", "auz", "avl", "ayh", "ayl", "ayn", "ayp", "bbz", "pga", "he", "iw", "ps", "pbt", "pbu", "pst", "prp", "prd", "ug", "ur", "ydd", "yds", "yih", "ji", "yi", "hbo", "men", "xmn", "fa", "jpr", "peo", "pes", "prs", "dv", "sam", "ckb"];
    const languageUtils = this.services?.languageUtils || new LanguageUtil(get());
    if (lng.toLowerCase().indexOf("-latn") > 1) return "ltr";
    return rtlLngs.includes(languageUtils.getLanguagePartFromCode(lng)) || lng.toLowerCase().indexOf("-arab") > 1 ? "rtl" : "ltr";
  }
  static createInstance(options = {}, callback) {
    const instance2 = new _I18n(options, callback);
    instance2.createInstance = _I18n.createInstance;
    return instance2;
  }
  cloneInstance(options = {}, callback = noop) {
    const forkResourceStore = options.forkResourceStore;
    if (forkResourceStore) {
      options = {
        ...options
      };
      delete options.forkResourceStore;
    }
    const mergedOptions = {
      ...this.options,
      preload: false,
      ...options,
      ...{
        isClone: true
      }
    };
    const clone = new _I18n(mergedOptions);
    if (options.debug !== void 0 || options.prefix !== void 0) {
      clone.logger = clone.logger.clone(options);
    }
    const membersToCopy = ["store", "services", "language"];
    membersToCopy.forEach((m) => {
      clone[m] = this[m];
    });
    clone.services = {
      ...this.services
    };
    clone.services.utils = {
      ...clone.services.utils,
      hasLoadedNamespace: clone.hasLoadedNamespace.bind(clone),
      reloadResources: clone.reloadResources.bind(clone)
    };
    if (forkResourceStore) {
      const copyData = (obj) => {
        const copied = Array.isArray(obj) ? [...obj] : {
          ...obj
        };
        Object.keys(copied).forEach((k) => {
          if (copied[k] && typeof copied[k] === "object") copied[k] = copyData(copied[k]);
        });
        return copied;
      };
      const clonedData = copyData(this.store.data);
      clone.store = new ResourceStore(clonedData, mergedOptions);
      clone.services.resourceStore = clone.store;
    }
    if (options.interpolation) {
      const defOpts = get();
      const mergedInterpolation = {
        ...defOpts.interpolation,
        ...this.options.interpolation,
        ...options.interpolation
      };
      const mergedForInterpolator = {
        ...mergedOptions,
        interpolation: mergedInterpolation
      };
      clone.services.interpolator = new Interpolator(mergedForInterpolator);
    }
    clone.translator = new Translator(clone.services, mergedOptions);
    clone.translator.on("*", (event, ...args) => {
      clone.emit(event, ...args);
    });
    clone.init(mergedOptions, callback);
    clone.translator.options = mergedOptions;
    clone.translator.backendConnector.newestCloneHasLoadedNamespace = clone.hasLoadedNamespace.bind(clone);
    return clone;
  }
  toJSON() {
    return {
      options: this.options,
      store: this.store,
      language: this.language,
      languages: this.languages,
      resolvedLanguage: this.resolvedLanguage
    };
  }
};
var instance = I18n.createInstance();
var createInstance = instance.createInstance;
var dir = instance.dir;
var init = instance.init;
var loadResources = instance.loadResources;
var reloadResources = instance.reloadResources;
var use = instance.use;
var changeLanguage = instance.changeLanguage;
var getFixedT = instance.getFixedT;
var t = instance.t;
var exists = instance.exists;
var setDefaultNamespace = instance.setDefaultNamespace;
var hasLoadedNamespace = instance.hasLoadedNamespace;
var loadNamespaces = instance.loadNamespaces;
var loadLanguages = instance.loadLanguages;

// apps/web/src/localization/index.mjs
var SUPPORTED_LOCALES = Object.freeze(["zh-Hans", "zh-Hant", "en", "es", "fr", "de", "pt-BR", "ja", "ru", "ar", "ko"]);
var supported = new Set(SUPPORTED_LOCALES);
var base = "zh-Hans";
var namespacePattern = /^[a-z][a-z0-9_.-]{0,63}$/;
var keyPattern = /^[A-Za-z][A-Za-z0-9_.-]{0,127}$/;
var reserved = /* @__PURE__ */ new Set(["__proto__", "prototype", "constructor"]);
var error = (code) => Object.assign(new Error(code), { code });
var plain = (value) => value !== null && typeof value === "object" && !Array.isArray(value) && [null, Object.prototype].includes(Object.getPrototypeOf(value));
var bounded = (value) => typeof value === "string" && value.length > 0 && value.length <= 256;
var fallback = () => Object.freeze({ schema_version: 1, effective_locale: base, default_locale: base, available_locales: Object.freeze([base]), revision: "local-unresolved", status: "degraded", fallback_reason: "provider_unavailable" });
var freezeContext = (value) => Object.freeze({ ...value, available_locales: Object.freeze([...value.available_locales]) });
var reasons = /* @__PURE__ */ new Set([null, "provider_absent", "provider_disabled", "provider_conflict", "provider_unavailable", "policy_invalid", "preference_unavailable"]);
function validateContext(value, personal) {
  const allowed = /* @__PURE__ */ new Set(["schema_version", "effective_locale", "default_locale", "available_locales", "preference_locale", "revision", "status", "fallback_reason"]);
  if (!plain(value) || Object.keys(value).some((k) => !allowed.has(k)) || value.schema_version !== 1 || !bounded(value.revision) || !["active", "disabled", "degraded"].includes(value.status) || !reasons.has(value.fallback_reason) || !Array.isArray(value.available_locales) || !value.available_locales.length || value.available_locales.length > 11 || value.available_locales.some((x) => !supported.has(x)) || new Set(value.available_locales).size !== value.available_locales.length || !value.available_locales.includes(base) || !value.available_locales.includes(value.effective_locale) || !value.available_locales.includes(value.default_locale) || !personal && Object.hasOwn(value, "preference_locale") || personal && !Object.hasOwn(value, "preference_locale") || Object.hasOwn(value, "preference_locale") && value.preference_locale !== null && !supported.has(value.preference_locale) || value.status !== "active" && (value.available_locales.length !== 1 || value.effective_locale !== base || value.default_locale !== base)) throw error("invalid_locale_context");
  return freezeContext(value);
}
function validatePreference(value) {
  if (!plain(value) || Object.keys(value).sort().join(",") !== "locale,revision" || value.locale !== null && !supported.has(value.locale) || typeof value.revision !== "string" || !/^\d{1,64}$/.test(value.revision)) throw error("invalid_locale_preference");
  return Object.freeze({ locale: value.locale, revision: value.revision });
}
function parameters(value) {
  if (!plain(value) || Object.keys(value).length > 64) throw error("invalid_translation_params");
  const result = /* @__PURE__ */ Object.create(null);
  for (const [key, item] of Object.entries(value)) {
    if (!/^[A-Za-z][A-Za-z0-9_]{0,63}$/.test(key) || reserved.has(key) || !(typeof item === "string" && item.length <= 8192 || typeof item === "number" && Number.isFinite(item))) throw error("invalid_translation_params");
    result[key] = item;
  }
  return result;
}
function messageParams(text) {
  if (typeof text !== "string" || !text.trim() || text.length > 16384 || /<\/?[A-Za-z][^>]*>|\$t\(|{{\s*-/.test(text)) throw error("invalid_translation_message");
  const names = [...text.matchAll(/{{\s*([A-Za-z][A-Za-z0-9_]*)\s*}}/g)].map((match) => match[1]);
  if (text.replace(/{{\s*[A-Za-z][A-Za-z0-9_]*\s*}}/g, "").includes("{{") || names.some((name) => reserved.has(name))) throw error("invalid_translation_message");
  return [...new Set(names)].sort().join(",");
}
var pluralRoot = (key) => key.replace(/_(zero|one|two|few|many|other)$/, "");
function createLocalizationClient({ request, readIdentity = () => "", onMissing = () => {
} } = {}) {
  if (typeof request !== "function" || typeof readIdentity !== "function") throw error("locale_transport_required");
  const engine = createInstance();
  void engine.init({
    lng: base,
    fallbackLng: base,
    supportedLngs: [...SUPPORTED_LOCALES],
    load: "currentOnly",
    initAsync: false,
    ns: [],
    defaultNS: false,
    resources: {},
    keySeparator: false,
    nsSeparator: false,
    returnNull: false,
    returnEmptyString: false,
    interpolation: { escapeValue: false, skipOnVariables: true },
    saveMissing: false
  });
  let identity = readIdentity(), epoch = 0, sequence = 0, dead = false, writing = false, preference = null, state = fallback(), controller = new AbortController();
  const listeners = /* @__PURE__ */ new Set(), generations = /* @__PURE__ */ new Map(), bundles = /* @__PURE__ */ new Map(), baseParams = /* @__PURE__ */ new Map(), missing = /* @__PURE__ */ new Set();
  let textRevision = 0, anonymousLocale = null, displayState = null;
  const emit = () => {
    textRevision++;
    for (const listener of [...listeners]) {
      try {
        listener();
      } catch {
      }
    }
  };
  function sync(notify = true) {
    if (dead) throw error("locale_client_disposed");
    const next = readIdentity();
    if (next !== identity) {
      anonymousLocale = null;
      displayState = null;
      identity = next;
      epoch++;
      sequence++;
      controller.abort();
      controller = new AbortController();
      preference = null;
      writing = false;
      state = fallback();
      if (notify) emit();
    }
    return { identity, epoch };
  }
  const current = (owner) => {
    sync();
    if (owner.epoch !== epoch || owner.identity !== identity) throw error("locale_identity_changed");
  };
  function adopt(next) {
    if (JSON.stringify(state) !== JSON.stringify(next)) {
      state = next;
      emit();
    }
    return state;
  }
  async function call(path, options, owner) {
    current(owner);
    const value = await request(path, { ...options, signal: controller.signal });
    current(owner);
    return value;
  }
  async function refresh() {
    const owner = sync(), turn = ++sequence;
    try {
      const response = await call("/localization/context", {}, owner);
      current(owner);
      if (turn !== sequence) return state;
      return adopt(validateContext(response, Boolean(identity)));
    } catch (cause) {
      current(owner);
      if (turn === sequence) adopt(fallback());
      return state;
    }
  }
  function validateBundle(owner, generation, value) {
    if (!namespacePattern.test(owner) || reserved.has(owner)) throw error("invalid_translation_namespace");
    if (!plain(value) || Object.keys(value).sort().join(",") !== "locale,messages,namespace,resource_version,schema_version" || value.schema_version !== 1 || value.namespace !== owner) throw error("namespace_mismatch");
    if (!supported.has(value.locale) || !bounded(value.resource_version) || !plain(value.messages)) throw error("invalid_translation_bundle");
    const entries = Object.entries(value.messages);
    if (!entries.length || entries.length > 5e3 || new TextEncoder().encode(JSON.stringify(value)).length > 262144) throw error("invalid_translation_bundle");
    const contracts = /* @__PURE__ */ new Map();
    for (const [key2, text] of entries) {
      if (!keyPattern.test(key2) || reserved.has(key2) || key2.split(".").some((x) => reserved.has(x))) throw error("invalid_translation_key");
      const root = pluralRoot(key2), params = messageParams(text);
      if (contracts.has(root) && contracts.get(root) !== params) throw error("translation_params_mismatch");
      contracts.set(root, params);
    }
    if (value.locale !== base) {
      const reference2 = baseParams.get(owner);
      if (!reference2) throw error("base_translation_required");
      for (const [key2, params] of contracts) if (!reference2.has(key2) || reference2.get(key2) !== params) throw error("translation_params_mismatch");
    }
    const key = owner + "\0" + value.locale, previous = bundles.get(key), serialized = JSON.stringify(value);
    if (previous && previous.generation === generation && previous.serialized !== serialized) throw error("translation_bundle_immutable");
    return { key, contracts, serialized };
  }
  const api = {
    getLocale() {
      sync();
      if (identity || state.status !== "active" || !anonymousLocale || !state.available_locales.includes(anonymousLocale)) return state;
      if (displayState?.source !== state || displayState.locale !== anonymousLocale) displayState = { source: state, locale: anonymousLocale, value: freezeContext({ ...state, effective_locale: anonymousLocale }) };
      return displayState.value;
    },
    getAnonymousLocale() {
      sync();
      return identity ? null : anonymousLocale;
    },
    setAnonymousLocale(locale) {
      sync();
      if (identity) throw error("locale_anonymous_required");
      if (locale !== null && !supported.has(locale)) throw error("unsupported_locale");
      if (locale !== null && (state.status !== "active" || !state.available_locales.includes(locale))) throw error("locale_unavailable");
      if (anonymousLocale !== locale) {
        anonymousLocale = locale;
        displayState = null;
        emit();
      }
    },
    getTextRevision() {
      sync();
      return textRevision;
    },
    getDirection() {
      return api.getLocale().effective_locale === "ar" ? "rtl" : "ltr";
    },
    subscribeLocale(listener) {
      if (typeof listener !== "function") throw error("invalid_locale_listener");
      sync();
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    async refresh() {
      await refresh();
      return api.getLocale();
    },
    async readPreference() {
      const owner = sync();
      if (!identity) throw error("locale_login_required");
      const response = await call("/me/locale", {}, owner);
      current(owner);
      preference = validatePreference(response);
      return preference;
    },
    async setPreference(locale, beforeWrite = () => {
    }) {
      if (typeof beforeWrite !== "function") throw error("invalid_locale_guard");
      beforeWrite();
      if (locale !== null && !supported.has(locale)) throw error("unsupported_locale");
      const owner = sync();
      if (!identity) throw error("locale_login_required");
      if (writing) throw error("locale_preference_busy");
      writing = true;
      try {
        if (!preference) await api.readPreference();
        current(owner);
        beforeWrite();
        const response = await call("/me/locale", {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ locale, expected_revision: preference.revision })
        }, owner);
        current(owner);
        const saved = validatePreference(response);
        preference = saved;
        await refresh();
        current(owner);
        return { preference: saved, context: state };
      } catch (cause) {
        current(owner);
        if (cause?.status === 409) {
          preference = null;
          await refresh();
          current(owner);
        }
        throw cause;
      } finally {
        if (owner.epoch === epoch) writing = false;
      }
    },
    // Host internals only; the loader must sync its identity before consulting this.
    getNamespaceGeneration(owner) {
      sync();
      return generations.get(owner) ?? null;
    },
    setNamespaceGeneration(owner, generation) {
      if (!namespacePattern.test(owner) || reserved.has(owner) || generation !== null && !bounded(generation)) throw error("invalid_translation_namespace");
      if (generations.get(owner) === generation) return;
      for (const locale of SUPPORTED_LOCALES) {
        engine.removeResourceBundle(locale, owner);
        bundles.delete(owner + "\0" + locale);
      }
      baseParams.delete(owner);
      generations.set(owner, generation);
      missing.clear();
      emit();
    },
    registerBundle(owner, generation, value) {
      if (!bounded(generation) || generations.get(owner) !== generation) return false;
      const checked = validateBundle(owner, generation, value);
      const messages = Object.fromEntries(Object.entries(value.messages));
      engine.removeResourceBundle(value.locale, owner);
      engine.addResourceBundle(value.locale, owner, messages, false, true);
      bundles.set(checked.key, { generation, serialized: checked.serialized });
      if (value.locale === base) baseParams.set(owner, checked.contracts);
      emit();
      return true;
    },
    /** Host display metadata must preserve the exact original on a missing key. */
    hasTranslation(namespace, key, params = {}) {
      const locale = api.getLocale().effective_locale;
      parameters(params);
      if (!namespacePattern.test(namespace) || !keyPattern.test(key)) return false;
      const messages = engine.getResourceBundle(locale, namespace);
      return Boolean(messages && Object.hasOwn(messages, key) && typeof messages[key] === "string");
    },
    t(namespace, key, params = {}, providedFallback) {
      const locale = api.getLocale().effective_locale, safe2 = parameters(params);
      if (!namespacePattern.test(namespace) || !keyPattern.test(key)) throw error("invalid_translation_key");
      const fallbackText = typeof providedFallback === "string" && providedFallback.trim() ? providedFallback : "内容暂不可用";
      const options = {
        lng: locale,
        ns: namespace,
        defaultValue: fallbackText,
        replace: safe2,
        nest: false,
        ...typeof safe2.count === "number" ? { count: safe2.count } : {}
      };
      if (!engine.exists(key, { ...options, fallbackLng: false })) {
        const mark = namespace + "\0" + key + "\0" + locale + "\0" + (generations.get(namespace) || "");
        if (!missing.has(mark)) {
          if (missing.size >= 1e3) missing.delete(missing.values().next().value);
          missing.add(mark);
          try {
            onMissing({ namespace, key, locale });
          } catch {
          }
        }
      }
      return String(engine.t(key, options));
    },
    formatNumber(value, options) {
      return new Intl.NumberFormat(api.getLocale().effective_locale, options).format(value);
    },
    formatDate(value, options) {
      return new Intl.DateTimeFormat(api.getLocale().effective_locale, options).format(value);
    },
    dispose() {
      if (dead) return;
      dead = true;
      epoch++;
      controller.abort();
      listeners.clear();
      preference = null;
      anonymousLocale = null;
      displayState = null;
      state = fallback();
    }
  };
  return Object.freeze(api);
}

// apps/web/src/localization/resources.mjs
var BASE = "zh-Hans";
var MAX_BYTES = 262144;
var MAX_NAMESPACES = 64;
var HEX = /^[a-f0-9]{64}$/;
var OWNER = /^[a-z][a-z0-9_-]{0,63}$/;
var PATH = /^[A-Za-z0-9_-][A-Za-z0-9_.-]*(?:\/[A-Za-z0-9_-][A-Za-z0-9_.-]*)*\.json$/;
var RESERVED = /* @__PURE__ */ new Set(["common", "platform", "app", "constructor", "prototype", "__proto__"]);
var plain2 = (v) => v !== null && typeof v === "object" && !Array.isArray(v) && [Object.prototype, null].includes(Object.getPrototypeOf(v));
var keys = (value, names) => plain2(value) && Object.keys(value).sort().join(",") === [...names].sort().join(",");
var failure = () => Error("locale_resource_unavailable");
var aborted = () => new DOMException("Locale publication has expired", "AbortError");
var noop2 = () => {
};
function publication(pluginId, ui) {
  if (!ui?.localization) return null;
  const index = ui.localization;
  if (!OWNER.test(pluginId) || RESERVED.has(pluginId) || !HEX.test(ui.asset_revision || "") || !keys(index, ["schema_version", "namespace", "base_locale", "generation", "locales"]) || index.schema_version !== 1 || index.namespace !== pluginId || index.base_locale !== BASE || !HEX.test(index.generation || "") || !plain2(index.locales) || !Object.hasOwn(index.locales, BASE) || Object.keys(index.locales).length > 11) throw failure();
  const locales2 = {};
  for (const locale of Object.keys(index.locales).sort()) {
    const row = index.locales[locale];
    if (!SUPPORTED_LOCALES.includes(locale) || !keys(row, ["asset", "sha256", "resource_version"]) || typeof row.asset !== "string" || row.asset.length > 240 || !PATH.test(row.asset) || row.asset.split("/").some((p) => [".", "..", "src", "tests", "node_modules", "vendor", "__pycache__"].includes(p)) || !HEX.test(row.sha256 || "") || typeof row.resource_version !== "string" || !row.resource_version || row.resource_version.length > 256) throw failure();
    locales2[locale] = Object.freeze({ ...row });
  }
  const descriptor = Object.freeze({ pluginId, namespace: pluginId, generation: index.generation, revision: ui.asset_revision, locales: Object.freeze(locales2) });
  return { ...descriptor, signature: JSON.stringify(descriptor) };
}
function withAbort(promise, signal) {
  if (signal.aborted) return Promise.reject(aborted());
  return new Promise((resolve, reject) => {
    const stop = () => {
      signal.removeEventListener("abort", stop);
      reject(aborted());
    };
    signal.addEventListener("abort", stop, { once: true });
    Promise.resolve(promise).then((value) => {
      signal.removeEventListener("abort", stop);
      signal.aborted ? reject(aborted()) : resolve(value);
    }, (error2) => {
      signal.removeEventListener("abort", stop);
      reject(error2);
    });
  });
}
async function readBounded(response, signal) {
  const length = response.headers?.get("content-length");
  if (!response.ok || length && (!/^\d+$/.test(length) || Number(length) > MAX_BYTES) || !response.body?.getReader) throw failure();
  const reader = response.body.getReader(), parts = [];
  let total = 0;
  try {
    while (true) {
      const { done, value } = await withAbort(reader.read(), signal);
      if (done) break;
      total += value.byteLength;
      if (total > MAX_BYTES) throw failure();
      parts.push(value);
    }
  } catch (error2) {
    void reader.cancel().catch(noop2);
    throw error2;
  } finally {
    reader.releaseLock();
  }
  if (!total) throw failure();
  const bytes = new Uint8Array(total);
  let offset = 0;
  for (const part of parts) {
    bytes.set(part, offset);
    offset += part.byteLength;
  }
  return bytes;
}
async function sha256(bytes) {
  if (!globalThis.crypto?.subtle) throw failure();
  return Array.from(new Uint8Array(await globalThis.crypto.subtle.digest("SHA-256", bytes)), (v) => v.toString(16).padStart(2, "0")).join("");
}
function createLocaleResourceLoader({ client, fetch: fetcher, readIdentity, eventTarget, document: document2, digest = sha256 }) {
  if (!client || ![fetcher, readIdentity, digest].every((v) => typeof v === "function")) throw failure();
  const entries = /* @__PURE__ */ new Map(), leases = /* @__PURE__ */ new Set();
  let owner = readIdentity(), stop = null;
  function retire(entry) {
    if (!entry || entry.retired) return;
    entry.retired = true;
    entry.controller.abort();
    for (const lease of entry.leases) if (lease.entry === entry) lease.entry = null;
    entry.leases.clear();
    if (entries.get(entry.namespace) === entry) {
      entries.delete(entry.namespace);
      client.setNamespaceGeneration(entry.namespace, null);
    }
  }
  function detach(lease) {
    const entry = lease.entry;
    lease.entry = null;
    if (!entry) return;
    entry.leases.delete(lease);
    if (!entry.leases.size) retire(entry);
  }
  function close(lease) {
    if (lease.closed) return;
    lease.closed = true;
    leases.delete(lease);
    lease.signal.removeEventListener("abort", lease.onAbort);
    lease.observationController?.abort();
    detach(lease);
  }
  function syncOwner() {
    const next = readIdentity();
    if (next !== owner) {
      owner = next;
      for (const lease of [...leases]) close(lease);
    }
  }
  function checkLease(lease) {
    syncOwner();
    if (lease.closed || lease.signal.aborted || lease.owner !== owner) throw aborted();
    lease.ensureCurrent();
  }
  function checkEntry(entry) {
    syncOwner();
    if (entry.retired || entry.owner !== owner || entries.get(entry.namespace) !== entry) throw aborted();
  }
  function bind(lease, descriptor) {
    checkLease(lease);
    if (!descriptor) {
      detach(lease);
      return null;
    }
    let entry = entries.get(descriptor.namespace);
    if (entry?.signature !== descriptor.signature) {
      if (entry) retire(entry);
      if (entries.size >= MAX_NAMESPACES) throw failure();
      entry = { ...descriptor, instance: Symbol("locale-publication-instance"), owner, controller: new AbortController(), leases: /* @__PURE__ */ new Set(), pending: /* @__PURE__ */ new Map(), loaded: /* @__PURE__ */ new Set(), retired: false };
      entries.set(entry.namespace, entry);
    }
    if (lease.entry !== entry) {
      detach(lease);
      entry.leases.add(lease);
      lease.entry = entry;
    }
    client.setNamespaceGeneration(entry.namespace, entry.generation);
    return entry;
  }
  function load(entry, locale) {
    checkEntry(entry);
    if (entry.loaded.has(locale)) return Promise.resolve();
    if (entry.pending.has(locale)) return entry.pending.get(locale);
    const row = entry.locales[locale];
    if (!row) return Promise.resolve();
    const task = (async () => {
      const signal = AbortSignal.any([entry.controller.signal, AbortSignal.timeout(1e4)]);
      const asset = row.asset.split("/").map(encodeURIComponent).join("/");
      const url = "/api/v1/hosted-plugins/" + encodeURIComponent(entry.pluginId) + "/asset-bundles/" + entry.revision + "/" + asset + "?locale_generation=" + entry.generation;
      const response = await withAbort(fetcher(url, { signal, cache: "no-store", redirect: "error", credentials: "same-origin" }), signal);
      checkEntry(entry);
      if (response.headers?.get("content-type")?.split(";")[0].trim() !== "application/json") throw failure();
      const bytes = await readBounded(response, signal);
      checkEntry(entry);
      if (await withAbort(digest(bytes), signal) !== row.sha256) throw failure();
      checkEntry(entry);
      const value = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes));
      if (value.locale !== locale || value.resource_version !== row.resource_version) throw failure();
      if (!client.registerBundle(entry.namespace, entry.generation, value)) throw aborted();
      entry.loaded.add(locale);
    })();
    entry.pending.set(locale, task);
    task.then(() => entry.pending.delete(locale), () => entry.pending.delete(locale));
    return task;
  }
  async function ensure(entry) {
    if (!entry) return;
    await load(entry, BASE);
    checkEntry(entry);
    const locale = client.getLocale().effective_locale;
    if (locale !== BASE && entry.locales[locale]) await load(entry, locale);
  }
  async function revalidate(lease) {
    if (lease.closed || lease.revalidating) return;
    lease.revalidating = true;
    const before = lease.entry, globalBefore = entries.get(lease.pluginId), observation = lease.observation;
    const controller = new AbortController();
    lease.observationController = controller;
    try {
      checkLease(lease);
      const signal = AbortSignal.any([lease.signal, controller.signal, AbortSignal.timeout(1e4)]);
      const ui = await withAbort(lease.revalidate({ signal }), signal);
      checkLease(lease);
      if (lease.observation !== observation || lease.entry !== before || entries.get(lease.pluginId) !== globalBefore) return;
      await withAbort(ensure(bind(lease, publication(lease.pluginId, ui))), signal);
    } catch {
      if (!lease.closed && lease.observation === observation && lease.entry === before && entries.get(lease.pluginId) === globalBefore) retire(before);
    } finally {
      if (lease.observationController === controller) lease.observationController = null;
      lease.revalidating = false;
      if (lease.pendingRevalidation && !lease.closed) {
        lease.pendingRevalidation = false;
        void revalidate(lease);
      }
    }
  }
  function requestRevalidation(lease) {
    if (lease.closed) return;
    lease.observation++;
    if (lease.revalidating) {
      lease.pendingRevalidation = true;
      lease.observationController?.abort();
      return;
    }
    void revalidate(lease);
  }
  const localeChanged = () => {
    syncOwner();
    for (const entry of entries.values()) void ensure(entry).catch(noop2);
  };
  const refresh = (event) => {
    syncOwner();
    for (const lease of [...leases]) if (!event?.detail || event.detail === lease.pluginId) requestRevalidation(lease);
  };
  const visible = () => {
    if (document2.visibilityState === "visible") refresh();
  };
  const storage = (event) => {
    if (event.key === null || ["dsh_token", "dsh_account"].includes(event.key)) syncOwner();
  };
  return Object.freeze({
    // Render may precede React effects/storage events. Close the old identity's
    // leases synchronously before exposing the adopted generation.
    getNamespaceGeneration(namespace) {
      syncOwner();
      return entries.has(namespace) ? client.getNamespaceGeneration(namespace) : null;
    },
    // Host-only lifetime proof. Identical publication bytes never revive an old entry.
    getNamespaceInstance(namespace) {
      syncOwner();
      return entries.get(namespace)?.instance ?? null;
    },
    captureResourceInstances() {
      syncOwner();
      return new Map([...entries].map(([namespace, entry]) => [namespace, entry.instance]));
    },
    start() {
      if (stop) throw Error("locale_resources_already_started");
      const unsubscribe = client.subscribeLocale(localeChanged);
      eventTarget.addEventListener("focus", refresh);
      eventTarget.addEventListener("dsh:plugin-state-changed", refresh);
      eventTarget.addEventListener("storage", storage);
      document2.addEventListener("visibilitychange", visible);
      let closed = false;
      stop = () => {
        if (closed) return;
        closed = true;
        unsubscribe();
        eventTarget.removeEventListener("focus", refresh);
        eventTarget.removeEventListener("dsh:plugin-state-changed", refresh);
        eventTarget.removeEventListener("storage", storage);
        document2.removeEventListener("visibilitychange", visible);
        for (const lease of [...leases]) close(lease);
        stop = null;
      };
      return stop;
    },
    async acquire({ pluginId, ui, signal, ensureCurrent, revalidate: readPublication }) {
      syncOwner();
      let descriptor = publication(pluginId, ui);
      if (!descriptor) return Object.freeze({ destroy: noop2 });
      if (!signal || signal.aborted || typeof signal.addEventListener !== "function" || typeof ensureCurrent !== "function" || typeof readPublication !== "function") throw aborted();
      const lease = { pluginId, owner, signal, ensureCurrent, revalidate: readPublication, entry: null, closed: false, revalidating: false, observation: 0, observationController: null, pendingRevalidation: false, onAbort: null };
      lease.onAbort = () => close(lease);
      leases.add(lease);
      signal.addEventListener("abort", lease.onAbort, { once: true });
      const observed = entries.get(descriptor.namespace);
      if (observed && observed.signature !== descriptor.signature) {
        const observation = lease.observation;
        const readSignal = AbortSignal.any([signal, AbortSignal.timeout(1e4)]);
        const fresh = await withAbort(lease.revalidate({ signal: readSignal }), readSignal);
        checkLease(lease);
        if (lease.observation !== observation) throw aborted();
        descriptor = publication(pluginId, fresh);
        const current = entries.get(pluginId);
        if (current !== observed && current?.signature !== descriptor?.signature) throw aborted();
        if (!descriptor && current === observed) retire(observed);
      }
      await withAbort(ensure(bind(lease, descriptor)), signal);
      checkLease(lease);
      return Object.freeze({ destroy() {
        close(lease);
      } });
    }
  });
}

// packages/dsh-ui/localization-base.mjs
var UI_BASE_MESSAGES = Object.freeze({
  "action.cancel": "取消",
  "action.delete": "删除",
  "action.confirm": "确定",
  "action.close": "关闭",
  "action.reload": "重新加载",
  "action.backChat": "返回对话",
  "page.loading": "页面加载中…",
  "page.failed": "页面加载失败，请重试。刷新前请确认没有未保存内容。",
  "page.preserveReload": "保存草稿并刷新重试",
  "notification.close": "关闭提醒",
  "asset.navOpen": "打开导航",
  "asset.navClose": "关闭导航",
  "asset.search": "搜索能力",
  "asset.placeholder": "搜索名称、描述或分类",
  "asset.layout": "显示方式",
  "asset.cards": "卡片",
  "asset.list": "列表",
  "asset.description": "查看内容与使用说明",
  "icon.box": "能力",
  "icon.layers": "分层",
  "icon.database": "数据",
  "icon.shield": "保障",
  "icon.file": "文档",
  "icon.message": "对话",
  "icon.sparkle": "智能",
  "icon.user": "用户",
  "icon.zap": "自动化",
  "icon.book": "知识",
  "icon.search": "检索",
  "icon.send": "发送",
  "icon.mic": "语音",
  "icon.hospital": "医疗机构",
  "icon.medicine": "药品",
  "icon.stethoscope": "诊疗",
  "icon.scale": "法规",
  "icon.clipboard": "清单",
  "icon.chart": "统计",
  "icon.workflow": "接线",
  "icon.plug": "插件",
  "icon.settings": "配置",
  "icon.globe": "网站",
  "icon.folder": "资料",
  "icon.archive": "归档",
  "icon.calendar": "日期",
  "icon.calculator": "计算",
  "icon.bell": "提醒",
  "icon.scan": "识别",
  "icon.briefcase": "工作",
  "icon.receipt": "费用",
  "icon.map": "地区",
  "icon.code": "开发",
  "icon.terminal": "诊断",
  "icon.flask": "测试",
  "icon.heart": "健康",
  "icon.bot": "机器人",
  "copy.block.aria": "复制此文本块",
  "copy.action": "复制",
  "copy.done": "已复制",
  "copy.failedSelected": "复制失败，已选中文本，请手动复制。",
  "copy.failedManual": "复制失败，请手动选择文本复制。",
  "preview.contentPreview": "内容预览",
  "preview.title": "原件预览",
  "preview.footer": "查看原始文件；整理结果与原件分别保留。",
  "preview.download": "下载原件",
  "preview.loading": "正在读取原件…",
  "preview.originalLabel": "原件",
  "preview.textLimit": "当前预览前120000字，完整原文请下载查看。",
  "preview.sheetLabel": "原件工作表",
  "preview.previousSection": "上一段",
  "preview.nextSection": "下一段",
  "preview.sheetRange": "原件范围 {{range}}；显示前28列。公式显示原式，未重算。",
  "preview.wordHint": "Word正文与表格内容预览；原排版请下载查看。",
  "preview.tableTitle": "原表 {{number}}",
  "preview.wordLimit": "当前仅预览这一段正文及前10张表、每表前50行；完整内容请下载原件。",
  "preview.unsupported": "该格式暂不支持浏览器预览，请下载原件查看。",
  "preview.failed": "原件读取失败",
  "preview.retry": "重试",
  "preview.pdfRetry": "重试本页",
  "preview.previousPage": "上一页",
  "preview.nextPage": "下一页",
  "preview.pageLoading": "正在读取第 {{number}} 页…",
  "preview.pageAria": "PDF第 {{number}} 页，共 {{total}} 页",
  "preview.pdfFailed": "PDF页面读取失败，请重试。",
  "preview.pageCounter": "{{number}} / {{total}}",
  "preview.readOnlyPdf": "只读PDF预览",
  "preview.readOnlyFile": "只读文件预览",
  "preview.openHint": "可打开公共预览窗口或下载原件。",
  "preview.open": "打开预览",
  "preview.bytesFailed": "原件字节读取失败",
  "preview.noBytes": "预览未返回原件字节",
  "preview.sheetIncomplete": "工作表预览结果不完整",
  "preview.responseIncomplete": "预览服务返回不完整",
  "preview.rangeLimit": "{{range}}（最多前{{rows}}行）",
  "preview.downloadNoBytes": "下载未返回文件字节",
  "preview.invalidFileId": "文件引用无效",
  "preview.invalidFileName": "文件名称无效",
  "fileInput.heading": "{{title}} · {{method}}",
  "fileInput.defaultLoading": "正在读取默认方法",
  "fileInput.governanceHint": "此处执行专业处理，方法开关和日常默认统一在治理概览配置。",
  "fileInput.revisions": "装载 {{version}} · 配置 {{revision}}",
  "fileInput.unread": "未读取",
  "fileInput.configLoading": "正在读取配置",
  "fileInput.configUnavailable": "配置服务未接入",
  "fileInput.notReady": "插件尚未就绪",
  "fileInput.tenantDisabled": "本租户未启用",
  "fileInput.methodDisabled": "当前方法未启用",
  "fileInput.action": "处理动作",
  "fileInput.pick": "选择文件",
  "fileInput.noFile": "尚未选择文件",
  "fileInput.fileAria": "处理文件",
  "fileInput.remove": "移除文件",
  "fileInput.preview": "文件预览",
  "fileInput.advanced": "服务器路径与高级处理",
  "fileInput.authorizedPath": "已授权的文件路径",
  "fileInput.path": "文件路径",
  "fileInput.pathPlaceholder": "仅访问当前账号有权限的文件",
  "fileInput.content": "写入内容",
  "fileInput.format": "目标格式",
  "fileInput.permissionHint": "路径与写入权限由服务端核验。写入及转换只有点击开始处理后执行。",
  "fileInput.nativeOnly": "此动作属于原生方法，请切换到原生方法。",
  "fileInput.limits": "{{formats}} · 最大 {{maxMB}} MB。文件不会自动加入个人空间。",
  "fileInput.running": "处理中…",
  "fileInput.run": "开始处理",
  "fileInput.cancel": "停止等待",
  "fileInput.refresh": "刷新状态",
  "fileInput.pathRequired": "此动作需要服务器路径，请移除文件或切换动作。",
  "fileInput.savedHint": "使用已保存设置；本次选择不修改默认。",
  "fileInput.results": "处理结果",
  "fileInput.resultSummary": "{{filename}} · {{engine}} · {{elapsed}} ms · {{time}}",
  "fileInput.noEngine": "后端未提供方法回执",
  "fileInput.noText": "未返回文本，请展开完整结构查看",
  "fileInput.download": "下载完整结果",
  "fileInput.structure": "版本与完整结构",
  "fileInput.emptyResults": "选择文件并执行后，展示当前方法的实际结果。",
  "fileInput.otherResults": "其他方法结果 · {{method}}",
  "fileInput.loadFailed": "读取失败",
  "fileInput.readFailed": "无法读取文件",
  "fileInput.runFailed": "处理失败",
  "fileInput.cancelled": "已停止等待，不显示迟到结果。",
  "fileInput.unsupported": "文件类型不支持",
  "fileInput.tooLarge": "文件超过 {{maxMB}} MB",
  "receipt.none": "本轮没有留下模型采用记录。",
  "receipt.unresolved": "解析结果未记录",
  "receipt.providerMissing": "供应商未回报",
  "receipt.unknown": "未记录",
  "receipt.requested": "（请求 {{model}}）",
  "receipt.modelLabel": "使用模型：",
  "receipt.providerLabel": "实际由谁提供：",
  "receipt.sourceLabel": "配置来源：",
  "receipt.confirmationLabel": "结果确认：",
  "receipt.confirmed": "已确认本轮真实调用",
  "receipt.unconfirmed": "未能确认",
  "receipt.revision": "第 {{revision}} 版",
  "receipt.elapsed": "用时 {{time}}",
  "receipt.seconds": "{{value}} 秒",
  "receipt.requestLabel": "本轮请求：",
  "receipt.effectiveLabel": "供应商实际采用：",
  "receipt.maxTokens": "最多输出 {{count}} token",
  "receipt.effort": "推理强度 {{value}}",
  "receipt.temperature": "随机性 {{value}}",
  "receipt.extraCount": "另有 {{count}} 项参数",
  "receipt.effort.off": "不启用",
  "receipt.effort.low": "较低",
  "receipt.effort.high": "较高",
  "receipt.effort.max": "最高",
  "receipt.source.product": "产品预置配置",
  "receipt.source.tenant": "本单位配置",
  "receipt.source.platformDefaults": "平台默认配置",
  "receipt.source.explicit": "本次指定",
  "receipt.source.saved": "已保存的设置",
  "receipt.source.default": "默认档位",
  "modelMode.native.label": "DSH原生会话",
  "modelMode.native.description": "官方Agent执行获权工具与持续会话",
  "modelMode.native.unavailable": "原生运行暂不可用，请稍后重试",
  "modelMode.account.unavailable": "当前账号不可用，请重新登录",
  "modelMode.native.dependencies": "原生执行依赖尚未就绪",
  "modelMode.dependencies": "执行依赖尚未就绪",
  "modelCapacity.unreadable": "模型通道运行状态暂不可读；配置已保存，但模型容量未确认生效。",
  "modelCosts.coverage": "历史只包含启用成本管理时仍保留的记录；未收到的供应商用量不在已知金额中。"
});

// packages/dsh-ui/localization.mjs
var rows = {
  "zh-Hant": {
    "preview.contentPreview": "內容預覽",
    "action.cancel": "取消",
    "action.delete": "刪除",
    "action.confirm": "確認",
    "action.close": "關閉",
    "action.reload": "重新載入",
    "action.backChat": "返回對話",
    "page.loading": "頁面載入中…",
    "page.failed": "頁面載入失敗，請重試。重新整理前，請確認沒有未儲存的內容。",
    "page.preserveReload": "儲存草稿並重新載入",
    "notification.close": "關閉通知",
    "asset.navOpen": "開啟導覽",
    "asset.navClose": "關閉導覽",
    "asset.search": "搜尋能力",
    "asset.placeholder": "搜尋名稱、描述或分類",
    "asset.layout": "顯示方式",
    "asset.cards": "卡片",
    "asset.list": "清單",
    "asset.description": "查看內容與使用說明",
    "icon.box": "能力",
    "icon.layers": "分層",
    "icon.database": "資料",
    "icon.shield": "保障",
    "icon.file": "文件",
    "icon.message": "對話",
    "icon.sparkle": "智慧",
    "icon.user": "使用者",
    "icon.zap": "自動化",
    "icon.book": "知識",
    "icon.search": "搜尋",
    "icon.send": "傳送",
    "icon.mic": "語音",
    "icon.hospital": "醫療機構",
    "icon.medicine": "藥品",
    "icon.stethoscope": "診療",
    "icon.scale": "法規",
    "icon.clipboard": "檢查清單",
    "icon.chart": "統計",
    "icon.workflow": "流程串接",
    "icon.plug": "外掛程式",
    "icon.settings": "設定",
    "icon.globe": "網站",
    "icon.folder": "資料",
    "icon.archive": "封存",
    "icon.calendar": "日期",
    "icon.calculator": "計算",
    "icon.bell": "提醒",
    "icon.scan": "辨識",
    "icon.briefcase": "工作",
    "icon.receipt": "費用",
    "icon.map": "地區",
    "icon.code": "開發",
    "icon.terminal": "診斷",
    "icon.flask": "測試",
    "icon.heart": "健康",
    "icon.bot": "機器人",
    "copy.block.aria": "複製此文字區塊",
    "copy.action": "複製",
    "copy.done": "已複製",
    "copy.failedSelected": "複製失敗，已選取文字，請手動複製。",
    "copy.failedManual": "複製失敗，請手動選取文字後複製。",
    "preview.title": "原件預覽",
    "preview.footer": "檢視原始檔案；整理結果與原件分別保留。",
    "preview.download": "下載原件",
    "preview.loading": "正在讀取原件…",
    "preview.originalLabel": "原件",
    "preview.textLimit": "目前預覽前120000字，完整原文請下載檢視。",
    "preview.sheetLabel": "原件工作表",
    "preview.previousSection": "上一段",
    "preview.nextSection": "下一段",
    "preview.sheetRange": "原件範圍 {{range}}；顯示前28欄。公式顯示原式，未重新計算。",
    "preview.wordHint": "Word正文與表格內容預覽；原排版請下載檢視。",
    "preview.tableTitle": "原表 {{number}}",
    "preview.wordLimit": "目前僅預覽這一段正文及前10張表、每表前50列；完整內容請下載原件。",
    "preview.unsupported": "此格式暫不支援瀏覽器預覽，請下載原件檢視。",
    "preview.failed": "原件讀取失敗",
    "preview.retry": "重試",
    "preview.pdfRetry": "重試本頁",
    "preview.previousPage": "上一頁",
    "preview.nextPage": "下一頁",
    "preview.pageLoading": "正在讀取第 {{number}} 頁…",
    "preview.pageAria": "PDF第 {{number}} 頁，共 {{total}} 頁",
    "preview.pdfFailed": "PDF頁面讀取失敗，請重試。",
    "preview.pageCounter": "{{number}} / {{total}}",
    "preview.readOnlyPdf": "唯讀PDF預覽",
    "preview.readOnlyFile": "唯讀檔案預覽",
    "preview.openHint": "可開啟公共預覽視窗或下載原件。",
    "preview.open": "開啟預覽",
    "preview.bytesFailed": "原件位元組讀取失敗",
    "preview.noBytes": "預覽未傳回原件位元組",
    "preview.sheetIncomplete": "工作表預覽結果不完整",
    "preview.responseIncomplete": "預覽服務傳回不完整",
    "preview.rangeLimit": "{{range}}（最多前{{rows}}列）",
    "preview.downloadNoBytes": "下載未傳回檔案位元組",
    "preview.invalidFileId": "檔案參照無效",
    "preview.invalidFileName": "檔案名稱無效",
    "fileInput.heading": "{{title}} · {{method}}",
    "fileInput.defaultLoading": "正在讀取預設方法",
    "fileInput.governanceHint": "此處執行專業處理，方法開關與日常預設統一在治理概覽設定。",
    "fileInput.revisions": "載入 {{version}} · 設定 {{revision}}",
    "fileInput.unread": "未讀取",
    "fileInput.configLoading": "正在讀取設定",
    "fileInput.configUnavailable": "設定服務未接入",
    "fileInput.notReady": "外掛尚未就緒",
    "fileInput.tenantDisabled": "本租戶未啟用",
    "fileInput.methodDisabled": "目前方法未啟用",
    "fileInput.action": "處理動作",
    "fileInput.pick": "選擇檔案",
    "fileInput.noFile": "尚未選擇檔案",
    "fileInput.fileAria": "處理檔案",
    "fileInput.remove": "移除檔案",
    "fileInput.preview": "檔案預覽",
    "fileInput.advanced": "伺服器路徑與進階處理",
    "fileInput.authorizedPath": "已授權的檔案路徑",
    "fileInput.path": "檔案路徑",
    "fileInput.pathPlaceholder": "僅存取目前帳號有權限的檔案",
    "fileInput.content": "寫入內容",
    "fileInput.format": "目標格式",
    "fileInput.permissionHint": "路徑與寫入權限由伺服器核驗。寫入及轉換僅在點選開始處理後執行。",
    "fileInput.nativeOnly": "此動作屬於原生方法，請切換至原生方法。",
    "fileInput.limits": "{{formats}} · 最大 {{maxMB}} MB。檔案不會自動加入個人空間。",
    "fileInput.running": "處理中…",
    "fileInput.run": "開始處理",
    "fileInput.cancel": "停止等待",
    "fileInput.refresh": "重新整理狀態",
    "fileInput.pathRequired": "此動作需要伺服器路徑，請移除檔案或切換動作。",
    "fileInput.savedHint": "使用已儲存設定；本次選擇不修改預設。",
    "fileInput.results": "處理結果",
    "fileInput.resultSummary": "{{filename}} · {{engine}} · {{elapsed}} ms · {{time}}",
    "fileInput.noEngine": "後端未提供方法回執",
    "fileInput.noText": "未傳回文字，請展開完整結構查看",
    "fileInput.download": "下載完整結果",
    "fileInput.structure": "版本與完整結構",
    "fileInput.emptyResults": "選擇檔案並執行後，顯示目前方法的實際結果。",
    "fileInput.otherResults": "其他方法結果 · {{method}}",
    "fileInput.loadFailed": "讀取失敗",
    "fileInput.readFailed": "無法讀取檔案",
    "fileInput.runFailed": "處理失敗",
    "fileInput.cancelled": "已停止等待，不顯示遲到結果。",
    "fileInput.unsupported": "不支援的檔案類型",
    "fileInput.tooLarge": "檔案超過 {{maxMB}} MB",
    "receipt.none": "本輪未留下模型採用紀錄。",
    "receipt.unresolved": "未記錄解析結果",
    "receipt.providerMissing": "供應商未回報",
    "receipt.unknown": "未記錄",
    "receipt.requested": "（請求 {{model}}）",
    "receipt.modelLabel": "使用模型：",
    "receipt.providerLabel": "實際由誰提供：",
    "receipt.sourceLabel": "設定來源：",
    "receipt.confirmationLabel": "結果確認：",
    "receipt.confirmed": "已確認本輪實際呼叫",
    "receipt.unconfirmed": "未能確認",
    "receipt.revision": "第 {{revision}} 版",
    "receipt.elapsed": "耗時 {{time}}",
    "receipt.seconds": "{{value}} 秒",
    "receipt.requestLabel": "本輪請求：",
    "receipt.effectiveLabel": "供應商實際採用：",
    "receipt.maxTokens": "最多輸出 {{count}} token",
    "receipt.effort": "推理強度 {{value}}",
    "receipt.temperature": "隨機性 {{value}}",
    "receipt.extraCount": "另有 {{count}} 項參數",
    "receipt.effort.off": "不啟用",
    "receipt.effort.low": "較低",
    "receipt.effort.high": "較高",
    "receipt.effort.max": "最高",
    "receipt.source.product": "產品預設設定",
    "receipt.source.tenant": "本單位設定",
    "receipt.source.platformDefaults": "平台預設設定",
    "receipt.source.explicit": "本次指定",
    "receipt.source.saved": "已儲存的設定",
    "receipt.source.default": "預設檔位",
    "modelMode.native.label": "DSH原生對話",
    "modelMode.native.description": "官方Agent執行獲授權工具與持續對話",
    "modelMode.native.unavailable": "原生執行暫不可用，請稍後重試",
    "modelMode.account.unavailable": "目前帳號不可用，請重新登入",
    "modelMode.native.dependencies": "原生執行依賴尚未就緒",
    "modelMode.dependencies": "執行依賴尚未就緒",
    "modelCapacity.unreadable": "暫時無法讀取模型通道執行狀態；設定已儲存，但尚未確認模型容量已生效。",
    "modelCosts.coverage": "歷史僅包含啟用成本管理時仍保留的紀錄；未收到的供應商用量不計入已知金額。"
  },
  "en": {
    "preview.contentPreview": "Content preview",
    "action.cancel": "Cancel",
    "action.delete": "Delete",
    "action.confirm": "Confirm",
    "action.close": "Close",
    "action.reload": "Reload",
    "action.backChat": "Back to chat",
    "page.loading": "Loading page…",
    "page.failed": "The page could not load. Please retry. Make sure you have no unsaved changes before refreshing.",
    "page.preserveReload": "Save drafts and reload",
    "notification.close": "Dismiss notification",
    "asset.navOpen": "Open navigation",
    "asset.navClose": "Close navigation",
    "asset.search": "Search capabilities",
    "asset.placeholder": "Search name, description or category",
    "asset.layout": "Display mode",
    "asset.cards": "Cards",
    "asset.list": "List",
    "asset.description": "View content and instructions",
    "icon.box": "Capability",
    "icon.layers": "Layers",
    "icon.database": "Data",
    "icon.shield": "Protection",
    "icon.file": "Document",
    "icon.message": "Chat",
    "icon.sparkle": "Intelligence",
    "icon.user": "User",
    "icon.zap": "Automation",
    "icon.book": "Knowledge",
    "icon.search": "Search",
    "icon.send": "Send",
    "icon.mic": "Voice",
    "icon.hospital": "Healthcare institution",
    "icon.medicine": "Medicine",
    "icon.stethoscope": "Diagnosis and treatment",
    "icon.scale": "Regulations",
    "icon.clipboard": "Checklist",
    "icon.chart": "Statistics",
    "icon.workflow": "Connections",
    "icon.plug": "Plugin",
    "icon.settings": "Configuration",
    "icon.globe": "Website",
    "icon.folder": "Materials",
    "icon.archive": "Archive",
    "icon.calendar": "Date",
    "icon.calculator": "Calculation",
    "icon.bell": "Reminder",
    "icon.scan": "Recognition",
    "icon.briefcase": "Work",
    "icon.receipt": "Cost",
    "icon.map": "Region",
    "icon.code": "Development",
    "icon.terminal": "Diagnostics",
    "icon.flask": "Testing",
    "icon.heart": "Health",
    "icon.bot": "Bot",
    "copy.block.aria": "Copy this text block",
    "copy.action": "Copy",
    "copy.done": "Copied",
    "copy.failedSelected": "Copy failed. The text is selected; copy it manually.",
    "copy.failedManual": "Copy failed. Select and copy the text manually.",
    "preview.title": "Original preview",
    "preview.footer": "View the original file; processed results and originals are kept separately.",
    "preview.download": "Download original",
    "preview.loading": "Loading original…",
    "preview.originalLabel": "Original",
    "preview.textLimit": "Showing the first 120000 characters. Download for the complete original.",
    "preview.sheetLabel": "Original worksheet",
    "preview.previousSection": "Previous section",
    "preview.nextSection": "Next section",
    "preview.sheetRange": "Original range {{range}}; first 28 columns. Formulas are shown as stored, without recalculation.",
    "preview.wordHint": "Word text and tables preview; download to view the original layout.",
    "preview.tableTitle": "Original table {{number}}",
    "preview.wordLimit": "Only this text section and the first 10 tables, up to 50 rows each, are shown. Download the original for complete content.",
    "preview.unsupported": "Browser preview is unavailable for this format. Download the original.",
    "preview.failed": "Original could not be loaded",
    "preview.retry": "Retry",
    "preview.pdfRetry": "Retry this page",
    "preview.previousPage": "Previous page",
    "preview.nextPage": "Next page",
    "preview.pageLoading": "Loading page {{number}}…",
    "preview.pageAria": "PDF page {{number}} of {{total}}",
    "preview.pdfFailed": "PDF page could not be loaded. Please retry.",
    "preview.pageCounter": "{{number}} / {{total}}",
    "preview.readOnlyPdf": "Read-only PDF preview",
    "preview.readOnlyFile": "Read-only file preview",
    "preview.openHint": "Open the shared preview window or download the original.",
    "preview.open": "Open preview",
    "preview.bytesFailed": "Failed to read original bytes",
    "preview.noBytes": "Preview returned no original bytes",
    "preview.sheetIncomplete": "Worksheet preview is incomplete",
    "preview.responseIncomplete": "Preview service response is incomplete",
    "preview.rangeLimit": "{{range}} (up to the first {{rows}} rows)",
    "preview.downloadNoBytes": "Download returned no file bytes",
    "preview.invalidFileId": "Invalid file reference",
    "preview.invalidFileName": "Invalid file name",
    "fileInput.heading": "{{title}} · {{method}}",
    "fileInput.defaultLoading": "Reading the default method",
    "fileInput.governanceHint": "Run professional processing here. Configure method switches and everyday defaults in the governance overview.",
    "fileInput.revisions": "Loaded {{version}} · Configuration {{revision}}",
    "fileInput.unread": "Not read",
    "fileInput.configLoading": "Reading configuration",
    "fileInput.configUnavailable": "Configuration service is not connected",
    "fileInput.notReady": "Plugin is not ready",
    "fileInput.tenantDisabled": "Not enabled for this tenant",
    "fileInput.methodDisabled": "Current method is not enabled",
    "fileInput.action": "Processing action",
    "fileInput.pick": "Choose file",
    "fileInput.noFile": "No file selected",
    "fileInput.fileAria": "File to process",
    "fileInput.remove": "Remove file",
    "fileInput.preview": "File preview",
    "fileInput.advanced": "Server path and advanced processing",
    "fileInput.authorizedPath": "Authorized file path",
    "fileInput.path": "File path",
    "fileInput.pathPlaceholder": "Only files accessible to the current account",
    "fileInput.content": "Content to write",
    "fileInput.format": "Target format",
    "fileInput.permissionHint": "The server checks path and write permissions. Writing and conversion run only after you click Start processing.",
    "fileInput.nativeOnly": "This action uses the native method. Switch to the native method.",
    "fileInput.limits": "{{formats}} · Maximum {{maxMB}} MB. Files are not automatically added to your personal space.",
    "fileInput.running": "Processing…",
    "fileInput.run": "Start processing",
    "fileInput.cancel": "Stop waiting",
    "fileInput.refresh": "Refresh status",
    "fileInput.pathRequired": "This action requires a server path. Remove the file or change the action.",
    "fileInput.savedHint": "Using saved settings; this selection does not change defaults.",
    "fileInput.results": "Processing results",
    "fileInput.resultSummary": "{{filename}} · {{engine}} · {{elapsed}} ms · {{time}}",
    "fileInput.noEngine": "The backend did not provide a method receipt",
    "fileInput.noText": "No text returned. Expand the full structure to inspect it.",
    "fileInput.download": "Download full result",
    "fileInput.structure": "Version and full structure",
    "fileInput.emptyResults": "Choose a file and run processing to see the actual result for the current method.",
    "fileInput.otherResults": "Other method results · {{method}}",
    "fileInput.loadFailed": "Read failed",
    "fileInput.readFailed": "Unable to read file",
    "fileInput.runFailed": "Processing failed",
    "fileInput.cancelled": "Stopped waiting. Late results will not be shown.",
    "fileInput.unsupported": "Unsupported file type",
    "fileInput.tooLarge": "File exceeds {{maxMB}} MB",
    "receipt.none": "No model usage record was left for this turn.",
    "receipt.unresolved": "Resolved model not recorded",
    "receipt.providerMissing": "Provider did not report",
    "receipt.unknown": "Not recorded",
    "receipt.requested": " (requested {{model}})",
    "receipt.modelLabel": "Model used:",
    "receipt.providerLabel": "Actually supplied by:",
    "receipt.sourceLabel": "Configuration source:",
    "receipt.confirmationLabel": "Confirmation:",
    "receipt.confirmed": "Actual call confirmed for this turn",
    "receipt.unconfirmed": "Could not confirm",
    "receipt.revision": "Revision {{revision}}",
    "receipt.elapsed": "Elapsed {{time}}",
    "receipt.seconds": "{{value}} s",
    "receipt.requestLabel": "This turn requested:",
    "receipt.effectiveLabel": "Provider actually used:",
    "receipt.maxTokens": "Up to {{count}} output tokens",
    "receipt.effort": "Reasoning effort {{value}}",
    "receipt.temperature": "Temperature {{value}}",
    "receipt.extraCount": "{{count}} additional parameters",
    "receipt.effort.off": "Off",
    "receipt.effort.low": "Low",
    "receipt.effort.high": "High",
    "receipt.effort.max": "Maximum",
    "receipt.source.product": "Product preset configuration",
    "receipt.source.tenant": "Organization configuration",
    "receipt.source.platformDefaults": "Platform defaults",
    "receipt.source.explicit": "Specified for this call",
    "receipt.source.saved": "Saved settings",
    "receipt.source.default": "Default profile",
    "modelMode.native.label": "DSH native conversation",
    "modelMode.native.description": "The official Agent runs authorized tools and persistent conversations",
    "modelMode.native.unavailable": "Native execution is temporarily unavailable; try again later",
    "modelMode.account.unavailable": "This account is unavailable; sign in again",
    "modelMode.native.dependencies": "Native execution dependencies are not ready",
    "modelMode.dependencies": "Execution dependencies are not ready",
    "modelCapacity.unreadable": "The model channel runtime status cannot currently be read. Configuration was saved, but model capacity has not been confirmed as applied.",
    "modelCosts.coverage": "History includes only records still retained when cost management was enabled. Provider usage that was not received is excluded from known amounts."
  },
  "es": {
    "preview.contentPreview": "Vista del contenido",
    "action.cancel": "Cancelar",
    "action.delete": "Eliminar",
    "action.confirm": "Confirmar",
    "action.close": "Cerrar",
    "action.reload": "Recargar",
    "action.backChat": "Volver al chat",
    "page.loading": "Cargando la página…",
    "page.failed": "No se pudo cargar la página. Inténtalo de nuevo. Antes de actualizarla, asegúrate de que no haya cambios sin guardar.",
    "page.preserveReload": "Guardar borradores y volver a cargar",
    "notification.close": "Descartar notificación",
    "asset.navOpen": "Abrir navegación",
    "asset.navClose": "Cerrar navegación",
    "asset.search": "Buscar capacidades",
    "asset.placeholder": "Buscar por nombre, descripción o categoría",
    "asset.layout": "Vista",
    "asset.cards": "Tarjetas",
    "asset.list": "Lista",
    "asset.description": "Ver contenido e instrucciones",
    "icon.box": "Capacidad",
    "icon.layers": "Capas",
    "icon.database": "Datos",
    "icon.shield": "Protección",
    "icon.file": "Documento",
    "icon.message": "Chat",
    "icon.sparkle": "Inteligencia",
    "icon.user": "Usuario",
    "icon.zap": "Automatización",
    "icon.book": "Conocimiento",
    "icon.search": "Búsqueda",
    "icon.send": "Enviar",
    "icon.mic": "Voz",
    "icon.hospital": "Institución de salud",
    "icon.medicine": "Medicamento",
    "icon.stethoscope": "Diagnóstico y tratamiento",
    "icon.scale": "Normativa",
    "icon.clipboard": "Lista de verificación",
    "icon.chart": "Estadísticas",
    "icon.workflow": "Conexiones",
    "icon.plug": "Complemento",
    "icon.settings": "Configuración",
    "icon.globe": "Sitio web",
    "icon.folder": "Materiales",
    "icon.archive": "Archivo",
    "icon.calendar": "Fecha",
    "icon.calculator": "Cálculo",
    "icon.bell": "Recordatorio",
    "icon.scan": "Reconocimiento",
    "icon.briefcase": "Trabajo",
    "icon.receipt": "Costo",
    "icon.map": "Región",
    "icon.code": "Desarrollo",
    "icon.terminal": "Diagnóstico",
    "icon.flask": "Pruebas",
    "icon.heart": "Salud",
    "icon.bot": "Bot",
    "copy.block.aria": "Copiar este bloque de texto",
    "copy.action": "Copiar",
    "copy.done": "Copiado",
    "copy.failedSelected": "No se pudo copiar. El texto está seleccionado; cópialo manualmente.",
    "copy.failedManual": "No se pudo copiar. Selecciona y copia el texto manualmente.",
    "preview.title": "Vista del original",
    "preview.footer": "Ver el original; los resultados procesados y originales se conservan por separado.",
    "preview.download": "Descargar original",
    "preview.loading": "Cargando original…",
    "preview.originalLabel": "Original",
    "preview.textLimit": "Se muestran los primeros 120000 caracteres. Descargue el original completo.",
    "preview.sheetLabel": "Hoja original",
    "preview.previousSection": "Sección anterior",
    "preview.nextSection": "Sección siguiente",
    "preview.sheetRange": "Rango original {{range}}; primeras 28 columnas. Fórmulas originales, sin recalcular.",
    "preview.wordHint": "Vista del texto y tablas de Word; descargue para ver el formato original.",
    "preview.tableTitle": "Tabla original {{number}}",
    "preview.wordLimit": "Solo este texto y las primeras 10 tablas, hasta 50 filas por tabla. Descargue el original para ver todo.",
    "preview.unsupported": "Este formato no admite vista previa. Descargue el original.",
    "preview.failed": "No se pudo cargar el original",
    "preview.retry": "Reintentar",
    "preview.pdfRetry": "Reintentar esta página",
    "preview.previousPage": "Página anterior",
    "preview.nextPage": "Página siguiente",
    "preview.pageLoading": "Cargando página {{number}}…",
    "preview.pageAria": "PDF página {{number}} de {{total}}",
    "preview.pdfFailed": "No se pudo cargar la página PDF. Reintente.",
    "preview.pageCounter": "{{number}} / {{total}}",
    "preview.readOnlyPdf": "Vista PDF de solo lectura",
    "preview.readOnlyFile": "Vista de archivo de solo lectura",
    "preview.openHint": "Abra la vista previa compartida o descargue el original.",
    "preview.open": "Abrir vista previa",
    "preview.bytesFailed": "Error al leer bytes del original",
    "preview.noBytes": "La vista previa no devolvió bytes originales",
    "preview.sheetIncomplete": "Vista de hoja incompleta",
    "preview.responseIncomplete": "Respuesta del servicio incompleta",
    "preview.rangeLimit": "{{range}} (hasta las primeras {{rows}} filas)",
    "preview.downloadNoBytes": "La descarga no devolvió bytes",
    "preview.invalidFileId": "Referencia de archivo no válida",
    "preview.invalidFileName": "Nombre de archivo no válido",
    "fileInput.heading": "{{title}} · {{method}}",
    "fileInput.defaultLoading": "Leyendo el método predeterminado",
    "fileInput.governanceHint": "Ejecuta aquí el procesamiento profesional. Configura los métodos y valores predeterminados en el resumen de gobernanza.",
    "fileInput.revisions": "Cargado {{version}} · Configuración {{revision}}",
    "fileInput.unread": "Sin leer",
    "fileInput.configLoading": "Leyendo configuración",
    "fileInput.configUnavailable": "El servicio de configuración no está conectado",
    "fileInput.notReady": "El complemento no está listo",
    "fileInput.tenantDisabled": "No habilitado para este inquilino",
    "fileInput.methodDisabled": "El método actual no está habilitado",
    "fileInput.action": "Acción de procesamiento",
    "fileInput.pick": "Elegir archivo",
    "fileInput.noFile": "Ningún archivo seleccionado",
    "fileInput.fileAria": "Archivo a procesar",
    "fileInput.remove": "Quitar archivo",
    "fileInput.preview": "Vista previa del archivo",
    "fileInput.advanced": "Ruta del servidor y procesamiento avanzado",
    "fileInput.authorizedPath": "Ruta de archivo autorizada",
    "fileInput.path": "Ruta del archivo",
    "fileInput.pathPlaceholder": "Solo archivos accesibles para la cuenta actual",
    "fileInput.content": "Contenido a escribir",
    "fileInput.format": "Formato de destino",
    "fileInput.permissionHint": "El servidor verifica los permisos de ruta y escritura. La escritura y conversión solo se ejecutan al pulsar Iniciar procesamiento.",
    "fileInput.nativeOnly": "Esta acción usa el método nativo. Cambia al método nativo.",
    "fileInput.limits": "{{formats}} · Máximo {{maxMB}} MB. Los archivos no se añaden automáticamente a tu espacio personal.",
    "fileInput.running": "Procesando…",
    "fileInput.run": "Iniciar procesamiento",
    "fileInput.cancel": "Dejar de esperar",
    "fileInput.refresh": "Actualizar estado",
    "fileInput.pathRequired": "Esta acción requiere una ruta del servidor. Quita el archivo o cambia la acción.",
    "fileInput.savedHint": "Se usan los ajustes guardados; esta selección no cambia los valores predeterminados.",
    "fileInput.results": "Resultados del procesamiento",
    "fileInput.resultSummary": "{{filename}} · {{engine}} · {{elapsed}} ms · {{time}}",
    "fileInput.noEngine": "El servidor no proporcionó un recibo del método",
    "fileInput.noText": "No se devolvió texto. Expande la estructura completa para verla.",
    "fileInput.download": "Descargar resultado completo",
    "fileInput.structure": "Versión y estructura completa",
    "fileInput.emptyResults": "Elige un archivo y ejecuta el procesamiento para ver el resultado real del método actual.",
    "fileInput.otherResults": "Resultados de otros métodos · {{method}}",
    "fileInput.loadFailed": "Error de lectura",
    "fileInput.readFailed": "No se puede leer el archivo",
    "fileInput.runFailed": "Error de procesamiento",
    "fileInput.cancelled": "Se dejó de esperar. No se mostrarán resultados tardíos.",
    "fileInput.unsupported": "Tipo de archivo no compatible",
    "fileInput.tooLarge": "El archivo supera {{maxMB}} MB",
    "receipt.none": "No quedó un registro del modelo utilizado en este turno.",
    "receipt.unresolved": "Modelo resuelto no registrado",
    "receipt.providerMissing": "El proveedor no lo informó",
    "receipt.unknown": "No registrado",
    "receipt.requested": " (solicitado: {{model}})",
    "receipt.modelLabel": "Modelo utilizado:",
    "receipt.providerLabel": "Proveedor real:",
    "receipt.sourceLabel": "Origen de la configuración:",
    "receipt.confirmationLabel": "Confirmación:",
    "receipt.confirmed": "Llamada real confirmada en este turno",
    "receipt.unconfirmed": "No se pudo confirmar",
    "receipt.revision": "Revisión {{revision}}",
    "receipt.elapsed": "Tiempo: {{time}}",
    "receipt.seconds": "{{value}} s",
    "receipt.requestLabel": "Solicitud de este turno:",
    "receipt.effectiveLabel": "Uso real del proveedor:",
    "receipt.maxTokens": "Hasta {{count}} tokens de salida",
    "receipt.effort": "Intensidad de razonamiento: {{value}}",
    "receipt.temperature": "Temperatura: {{value}}",
    "receipt.extraCount": "{{count}} parámetros adicionales",
    "receipt.effort.off": "Desactivada",
    "receipt.effort.low": "Baja",
    "receipt.effort.high": "Alta",
    "receipt.effort.max": "Máxima",
    "receipt.source.product": "Configuración predefinida del producto",
    "receipt.source.tenant": "Configuración de la organización",
    "receipt.source.platformDefaults": "Valores predeterminados de la plataforma",
    "receipt.source.explicit": "Especificado para esta llamada",
    "receipt.source.saved": "Ajustes guardados",
    "receipt.source.default": "Perfil predeterminado",
    "modelMode.native.label": "Conversación nativa de DSH",
    "modelMode.native.description": "El Agent oficial ejecuta herramientas autorizadas y conversaciones persistentes",
    "modelMode.native.unavailable": "La ejecución nativa no está disponible temporalmente; inténtelo más tarde",
    "modelMode.account.unavailable": "Esta cuenta no está disponible; vuelva a iniciar sesión",
    "modelMode.native.dependencies": "Las dependencias de ejecución nativa aún no están listas",
    "modelMode.dependencies": "Las dependencias de ejecución aún no están listas",
    "modelCapacity.unreadable": "No se puede leer el estado de ejecución del canal de modelos. La configuración se guardó, pero no se ha confirmado que la capacidad del modelo esté aplicada.",
    "modelCosts.coverage": "El historial solo incluye los registros que seguían conservados al activar la gestión de costes. El uso del proveedor no recibido queda fuera de los importes conocidos."
  },
  "fr": {
    "preview.contentPreview": "Aperçu du contenu",
    "action.cancel": "Annuler",
    "action.delete": "Supprimer",
    "action.confirm": "Confirmer",
    "action.close": "Fermer",
    "action.reload": "Recharger",
    "action.backChat": "Retour à la conversation",
    "page.loading": "Chargement de la page…",
    "page.failed": "Impossible de charger la page. Veuillez réessayer. Avant d’actualiser la page, vérifiez qu’il ne reste aucune modification non enregistrée.",
    "page.preserveReload": "Enregistrer les brouillons et recharger",
    "notification.close": "Masquer la notification",
    "asset.navOpen": "Ouvrir la navigation",
    "asset.navClose": "Fermer la navigation",
    "asset.search": "Rechercher des capacités",
    "asset.placeholder": "Rechercher par nom, description ou catégorie",
    "asset.layout": "Affichage",
    "asset.cards": "Cartes",
    "asset.list": "Liste",
    "asset.description": "Voir le contenu et le mode d’emploi",
    "icon.box": "Capacité",
    "icon.layers": "Couches",
    "icon.database": "Données",
    "icon.shield": "Protection",
    "icon.file": "Document",
    "icon.message": "Conversation",
    "icon.sparkle": "Intelligence",
    "icon.user": "Utilisateur",
    "icon.zap": "Automatisation",
    "icon.book": "Connaissances",
    "icon.search": "Recherche",
    "icon.send": "Envoyer",
    "icon.mic": "Voix",
    "icon.hospital": "Établissement de santé",
    "icon.medicine": "Médicament",
    "icon.stethoscope": "Diagnostic et traitement",
    "icon.scale": "Réglementation",
    "icon.clipboard": "Liste de contrôle",
    "icon.chart": "Statistiques",
    "icon.workflow": "Connexions",
    "icon.plug": "Plug-in",
    "icon.settings": "Configuration",
    "icon.globe": "Site web",
    "icon.folder": "Documents",
    "icon.archive": "Archives",
    "icon.calendar": "Date",
    "icon.calculator": "Calcul",
    "icon.bell": "Rappel",
    "icon.scan": "Reconnaissance",
    "icon.briefcase": "Travail",
    "icon.receipt": "Coût",
    "icon.map": "Région",
    "icon.code": "Développement",
    "icon.terminal": "Diagnostic",
    "icon.flask": "Tests",
    "icon.heart": "Santé",
    "icon.bot": "Bot",
    "copy.block.aria": "Copier ce bloc de texte",
    "copy.action": "Copier",
    "copy.done": "Copié",
    "copy.failedSelected": "Échec de la copie. Le texte est sélectionné ; copiez-le manuellement.",
    "copy.failedManual": "Échec de la copie. Sélectionnez et copiez le texte manuellement.",
    "preview.title": "Aperçu de l’original",
    "preview.footer": "Voir le fichier original ; résultats traités et originaux sont conservés séparément.",
    "preview.download": "Télécharger l’original",
    "preview.loading": "Chargement de l’original…",
    "preview.originalLabel": "Original",
    "preview.textLimit": "Les 120000 premiers caractères sont affichés. Téléchargez l’original complet.",
    "preview.sheetLabel": "Feuille originale",
    "preview.previousSection": "Section précédente",
    "preview.nextSection": "Section suivante",
    "preview.sheetRange": "Plage originale {{range}} ; 28 premières colonnes. Formules stockées, sans recalcul.",
    "preview.wordHint": "Aperçu du texte et des tableaux Word ; téléchargez pour voir la mise en page originale.",
    "preview.tableTitle": "Tableau original {{number}}",
    "preview.wordLimit": "Seuls cette section et les 10 premiers tableaux, limités à 50 lignes chacun, sont affichés. Téléchargez l’original complet.",
    "preview.unsupported": "Aperçu indisponible pour ce format. Téléchargez l’original.",
    "preview.failed": "Échec de lecture de l’original",
    "preview.retry": "Réessayer",
    "preview.pdfRetry": "Réessayer cette page",
    "preview.previousPage": "Page précédente",
    "preview.nextPage": "Page suivante",
    "preview.pageLoading": "Chargement de la page {{number}}…",
    "preview.pageAria": "Page PDF {{number}} sur {{total}}",
    "preview.pdfFailed": "Échec de lecture de la page PDF. Réessayez.",
    "preview.pageCounter": "{{number}} / {{total}}",
    "preview.readOnlyPdf": "Aperçu PDF en lecture seule",
    "preview.readOnlyFile": "Aperçu du fichier en lecture seule",
    "preview.openHint": "Ouvrez l’aperçu partagé ou téléchargez l’original.",
    "preview.open": "Ouvrir l’aperçu",
    "preview.bytesFailed": "Échec de lecture des octets originaux",
    "preview.noBytes": "Aucun octet original renvoyé par l’aperçu",
    "preview.sheetIncomplete": "Aperçu de feuille incomplet",
    "preview.responseIncomplete": "Réponse du service d’aperçu incomplète",
    "preview.rangeLimit": "{{range}} (jusqu’aux {{rows}} premières lignes)",
    "preview.downloadNoBytes": "Le téléchargement n’a renvoyé aucun octet",
    "preview.invalidFileId": "Référence de fichier invalide",
    "preview.invalidFileName": "Nom de fichier invalide",
    "fileInput.heading": "{{title}} · {{method}}",
    "fileInput.defaultLoading": "Lecture de la méthode par défaut",
    "fileInput.governanceHint": "Exécutez ici le traitement professionnel. Configurez les méthodes et les valeurs par défaut dans la vue de gouvernance.",
    "fileInput.revisions": "Chargé {{version}} · Configuration {{revision}}",
    "fileInput.unread": "Non lu",
    "fileInput.configLoading": "Lecture de la configuration",
    "fileInput.configUnavailable": "Le service de configuration n’est pas connecté",
    "fileInput.notReady": "Le module n’est pas prêt",
    "fileInput.tenantDisabled": "Non activé pour ce locataire",
    "fileInput.methodDisabled": "La méthode actuelle n’est pas activée",
    "fileInput.action": "Action de traitement",
    "fileInput.pick": "Choisir un fichier",
    "fileInput.noFile": "Aucun fichier sélectionné",
    "fileInput.fileAria": "Fichier à traiter",
    "fileInput.remove": "Retirer le fichier",
    "fileInput.preview": "Aperçu du fichier",
    "fileInput.advanced": "Chemin serveur et traitement avancé",
    "fileInput.authorizedPath": "Chemin de fichier autorisé",
    "fileInput.path": "Chemin du fichier",
    "fileInput.pathPlaceholder": "Uniquement les fichiers accessibles au compte actuel",
    "fileInput.content": "Contenu à écrire",
    "fileInput.format": "Format cible",
    "fileInput.permissionHint": "Le serveur vérifie les autorisations du chemin et d’écriture. L’écriture et la conversion ne démarrent qu’après un clic sur Démarrer le traitement.",
    "fileInput.nativeOnly": "Cette action utilise la méthode native. Passez à la méthode native.",
    "fileInput.limits": "{{formats}} · Maximum {{maxMB}} Mo. Les fichiers ne sont pas ajoutés automatiquement à votre espace personnel.",
    "fileInput.running": "Traitement…",
    "fileInput.run": "Démarrer le traitement",
    "fileInput.cancel": "Arrêter l’attente",
    "fileInput.refresh": "Actualiser l’état",
    "fileInput.pathRequired": "Cette action nécessite un chemin serveur. Retirez le fichier ou changez d’action.",
    "fileInput.savedHint": "Paramètres enregistrés utilisés ; cette sélection ne modifie pas les valeurs par défaut.",
    "fileInput.results": "Résultats du traitement",
    "fileInput.resultSummary": "{{filename}} · {{engine}} · {{elapsed}} ms · {{time}}",
    "fileInput.noEngine": "Le serveur n’a pas fourni de reçu de méthode",
    "fileInput.noText": "Aucun texte renvoyé. Développez la structure complète pour la consulter.",
    "fileInput.download": "Télécharger le résultat complet",
    "fileInput.structure": "Version et structure complète",
    "fileInput.emptyResults": "Choisissez un fichier et lancez le traitement pour voir le résultat réel de la méthode actuelle.",
    "fileInput.otherResults": "Résultats des autres méthodes · {{method}}",
    "fileInput.loadFailed": "Échec de la lecture",
    "fileInput.readFailed": "Impossible de lire le fichier",
    "fileInput.runFailed": "Échec du traitement",
    "fileInput.cancelled": "Attente arrêtée. Les résultats tardifs ne seront pas affichés.",
    "fileInput.unsupported": "Type de fichier non pris en charge",
    "fileInput.tooLarge": "Le fichier dépasse {{maxMB}} Mo",
    "receipt.none": "Aucune trace du modèle utilisé n’a été conservée pour ce tour.",
    "receipt.unresolved": "Modèle résolu non enregistré",
    "receipt.providerMissing": "Le fournisseur ne l’a pas indiqué",
    "receipt.unknown": "Non enregistré",
    "receipt.requested": " (demandé : {{model}})",
    "receipt.modelLabel": "Modèle utilisé :",
    "receipt.providerLabel": "Fournisseur réel :",
    "receipt.sourceLabel": "Origine de la configuration :",
    "receipt.confirmationLabel": "Confirmation :",
    "receipt.confirmed": "Appel réel confirmé pour ce tour",
    "receipt.unconfirmed": "Confirmation impossible",
    "receipt.revision": "Révision {{revision}}",
    "receipt.elapsed": "Durée : {{time}}",
    "receipt.seconds": "{{value}} s",
    "receipt.requestLabel": "Demande de ce tour :",
    "receipt.effectiveLabel": "Utilisation réelle du fournisseur :",
    "receipt.maxTokens": "Jusqu’à {{count}} tokens en sortie",
    "receipt.effort": "Intensité du raisonnement : {{value}}",
    "receipt.temperature": "Température : {{value}}",
    "receipt.extraCount": "{{count}} paramètres supplémentaires",
    "receipt.effort.off": "Désactivée",
    "receipt.effort.low": "Faible",
    "receipt.effort.high": "Élevée",
    "receipt.effort.max": "Maximale",
    "receipt.source.product": "Configuration prédéfinie du produit",
    "receipt.source.tenant": "Configuration de l’organisation",
    "receipt.source.platformDefaults": "Valeurs par défaut de la plateforme",
    "receipt.source.explicit": "Choisi pour cet appel",
    "receipt.source.saved": "Paramètres enregistrés",
    "receipt.source.default": "Profil par défaut",
    "modelMode.native.label": "Conversation native DSH",
    "modelMode.native.description": "L’Agent officiel exécute les outils autorisés et les conversations persistantes",
    "modelMode.native.unavailable": "L’exécution native est temporairement indisponible ; réessayez plus tard",
    "modelMode.account.unavailable": "Ce compte est indisponible ; reconnectez-vous",
    "modelMode.native.dependencies": "Les dépendances de l’exécution native ne sont pas encore prêtes",
    "modelMode.dependencies": "Les dépendances d’exécution ne sont pas encore prêtes",
    "modelCapacity.unreadable": "L’état d’exécution du canal de modèles est illisible pour le moment. La configuration a été enregistrée, mais l’application de la capacité du modèle n’a pas été confirmée.",
    "modelCosts.coverage": "L’historique comprend uniquement les enregistrements encore conservés lors de l’activation de la gestion des coûts. Les usages du fournisseur non reçus ne sont pas inclus dans les montants connus."
  },
  "de": {
    "preview.contentPreview": "Inhaltsvorschau",
    "action.cancel": "Abbrechen",
    "action.delete": "Löschen",
    "action.confirm": "Bestätigen",
    "action.close": "Schließen",
    "action.reload": "Neu laden",
    "action.backChat": "Zurück zum Chat",
    "page.loading": "Seite wird geladen…",
    "page.failed": "Die Seite konnte nicht geladen werden. Bitte versuchen Sie es erneut. Vergewissern Sie sich vor dem Aktualisieren, dass keine ungespeicherten Änderungen vorhanden sind.",
    "page.preserveReload": "Entwürfe speichern und neu laden",
    "notification.close": "Benachrichtigung ausblenden",
    "asset.navOpen": "Navigation öffnen",
    "asset.navClose": "Navigation schließen",
    "asset.search": "Fähigkeiten suchen",
    "asset.placeholder": "Name, Beschreibung oder Kategorie suchen",
    "asset.layout": "Ansicht",
    "asset.cards": "Karten",
    "asset.list": "Liste",
    "asset.description": "Inhalt und Anleitung anzeigen",
    "icon.box": "Fähigkeit",
    "icon.layers": "Ebenen",
    "icon.database": "Daten",
    "icon.shield": "Schutz",
    "icon.file": "Dokument",
    "icon.message": "Chat",
    "icon.sparkle": "Intelligenz",
    "icon.user": "Benutzer",
    "icon.zap": "Automatisierung",
    "icon.book": "Wissen",
    "icon.search": "Suche",
    "icon.send": "Senden",
    "icon.mic": "Sprache",
    "icon.hospital": "Gesundheitseinrichtung",
    "icon.medicine": "Arzneimittel",
    "icon.stethoscope": "Diagnostik und Behandlung",
    "icon.scale": "Vorschriften",
    "icon.clipboard": "Checkliste",
    "icon.chart": "Statistik",
    "icon.workflow": "Verbindungen",
    "icon.plug": "Plugin",
    "icon.settings": "Konfiguration",
    "icon.globe": "Website",
    "icon.folder": "Materialien",
    "icon.archive": "Archiv",
    "icon.calendar": "Datum",
    "icon.calculator": "Berechnung",
    "icon.bell": "Erinnerung",
    "icon.scan": "Erkennung",
    "icon.briefcase": "Arbeit",
    "icon.receipt": "Kosten",
    "icon.map": "Region",
    "icon.code": "Entwicklung",
    "icon.terminal": "Diagnose",
    "icon.flask": "Test",
    "icon.heart": "Gesundheit",
    "icon.bot": "Bot",
    "copy.block.aria": "Diesen Textblock kopieren",
    "copy.action": "Kopieren",
    "copy.done": "Kopiert",
    "copy.failedSelected": "Kopieren fehlgeschlagen. Der Text ist ausgewählt; kopieren Sie ihn bitte manuell.",
    "copy.failedManual": "Kopieren fehlgeschlagen. Markieren Sie den Text und kopieren Sie ihn manuell.",
    "preview.title": "Originalvorschau",
    "preview.footer": "Originaldatei anzeigen; Ergebnisse und Originale werden getrennt aufbewahrt.",
    "preview.download": "Original herunterladen",
    "preview.loading": "Original wird geladen…",
    "preview.originalLabel": "Original",
    "preview.textLimit": "Die ersten 120000 Zeichen werden angezeigt. Vollständiges Original herunterladen.",
    "preview.sheetLabel": "Originalarbeitsblatt",
    "preview.previousSection": "Vorheriger Abschnitt",
    "preview.nextSection": "Nächster Abschnitt",
    "preview.sheetRange": "Originalbereich {{range}}; erste 28 Spalten. Gespeicherte Formeln ohne Neuberechnung.",
    "preview.wordHint": "Vorschau von Word-Text und Tabellen; Originallayout bitte herunterladen.",
    "preview.tableTitle": "Originaltabelle {{number}}",
    "preview.wordLimit": "Nur dieser Textabschnitt und die ersten 10 Tabellen mit je bis zu 50 Zeilen. Vollständiges Original herunterladen.",
    "preview.unsupported": "Keine Browser-Vorschau für dieses Format. Original herunterladen.",
    "preview.failed": "Original konnte nicht geladen werden",
    "preview.retry": "Erneut versuchen",
    "preview.pdfRetry": "Diese Seite erneut versuchen",
    "preview.previousPage": "Vorherige Seite",
    "preview.nextPage": "Nächste Seite",
    "preview.pageLoading": "Seite {{number}} wird geladen…",
    "preview.pageAria": "PDF-Seite {{number}} von {{total}}",
    "preview.pdfFailed": "PDF-Seite konnte nicht geladen werden. Bitte erneut versuchen.",
    "preview.pageCounter": "{{number}} / {{total}}",
    "preview.readOnlyPdf": "Schreibgeschützte PDF-Vorschau",
    "preview.readOnlyFile": "Schreibgeschützte Dateivorschau",
    "preview.openHint": "Gemeinsame Vorschau öffnen oder Original herunterladen.",
    "preview.open": "Vorschau öffnen",
    "preview.bytesFailed": "Originalbytes konnten nicht gelesen werden",
    "preview.noBytes": "Vorschau lieferte keine Originalbytes",
    "preview.sheetIncomplete": "Arbeitsblattvorschau unvollständig",
    "preview.responseIncomplete": "Antwort des Vorschaudienstes unvollständig",
    "preview.rangeLimit": "{{range}} (höchstens die ersten {{rows}} Zeilen)",
    "preview.downloadNoBytes": "Download lieferte keine Dateibytes",
    "preview.invalidFileId": "Ungültiger Dateiverweis",
    "preview.invalidFileName": "Ungültiger Dateiname",
    "fileInput.heading": "{{title}} · {{method}}",
    "fileInput.defaultLoading": "Standardmethode wird gelesen",
    "fileInput.governanceHint": "Hier führen Sie die professionelle Verarbeitung aus. Methodenschalter und Alltagsstandards werden in der Verwaltungsübersicht konfiguriert.",
    "fileInput.revisions": "Geladen {{version}} · Konfiguration {{revision}}",
    "fileInput.unread": "Nicht gelesen",
    "fileInput.configLoading": "Konfiguration wird gelesen",
    "fileInput.configUnavailable": "Konfigurationsdienst ist nicht verbunden",
    "fileInput.notReady": "Plugin ist noch nicht bereit",
    "fileInput.tenantDisabled": "Für diesen Mandanten nicht aktiviert",
    "fileInput.methodDisabled": "Aktuelle Methode ist nicht aktiviert",
    "fileInput.action": "Verarbeitungsaktion",
    "fileInput.pick": "Datei auswählen",
    "fileInput.noFile": "Keine Datei ausgewählt",
    "fileInput.fileAria": "Zu verarbeitende Datei",
    "fileInput.remove": "Datei entfernen",
    "fileInput.preview": "Dateivorschau",
    "fileInput.advanced": "Serverpfad und erweiterte Verarbeitung",
    "fileInput.authorizedPath": "Autorisierter Dateipfad",
    "fileInput.path": "Dateipfad",
    "fileInput.pathPlaceholder": "Nur Dateien mit Zugriff für das aktuelle Konto",
    "fileInput.content": "Zu schreibender Inhalt",
    "fileInput.format": "Zielformat",
    "fileInput.permissionHint": "Der Server prüft Pfad- und Schreibrechte. Schreiben und Konvertieren starten erst nach einem Klick auf Verarbeitung starten.",
    "fileInput.nativeOnly": "Diese Aktion nutzt die native Methode. Wechseln Sie zur nativen Methode.",
    "fileInput.limits": "{{formats}} · Maximal {{maxMB}} MB. Dateien werden nicht automatisch zum persönlichen Bereich hinzugefügt.",
    "fileInput.running": "Verarbeitung…",
    "fileInput.run": "Verarbeitung starten",
    "fileInput.cancel": "Warten beenden",
    "fileInput.refresh": "Status aktualisieren",
    "fileInput.pathRequired": "Diese Aktion benötigt einen Serverpfad. Entfernen Sie die Datei oder ändern Sie die Aktion.",
    "fileInput.savedHint": "Gespeicherte Einstellungen werden verwendet; diese Auswahl ändert keine Standardwerte.",
    "fileInput.results": "Verarbeitungsergebnisse",
    "fileInput.resultSummary": "{{filename}} · {{engine}} · {{elapsed}} ms · {{time}}",
    "fileInput.noEngine": "Das Backend hat keinen Methodenbeleg geliefert",
    "fileInput.noText": "Kein Text zurückgegeben. Öffnen Sie die vollständige Struktur zur Ansicht.",
    "fileInput.download": "Vollständiges Ergebnis herunterladen",
    "fileInput.structure": "Version und vollständige Struktur",
    "fileInput.emptyResults": "Wählen Sie eine Datei und starten Sie die Verarbeitung, um das tatsächliche Ergebnis der aktuellen Methode zu sehen.",
    "fileInput.otherResults": "Ergebnisse anderer Methoden · {{method}}",
    "fileInput.loadFailed": "Lesen fehlgeschlagen",
    "fileInput.readFailed": "Datei kann nicht gelesen werden",
    "fileInput.runFailed": "Verarbeitung fehlgeschlagen",
    "fileInput.cancelled": "Warten beendet. Verspätete Ergebnisse werden nicht angezeigt.",
    "fileInput.unsupported": "Dateityp nicht unterstützt",
    "fileInput.tooLarge": "Datei überschreitet {{maxMB}} MB",
    "receipt.none": "Für diesen Durchgang wurde kein Nachweis der Modellnutzung gespeichert.",
    "receipt.unresolved": "Aufgelöstes Modell nicht erfasst",
    "receipt.providerMissing": "Vom Anbieter nicht gemeldet",
    "receipt.unknown": "Nicht erfasst",
    "receipt.requested": " (angefordert: {{model}})",
    "receipt.modelLabel": "Verwendetes Modell:",
    "receipt.providerLabel": "Tatsächlicher Anbieter:",
    "receipt.sourceLabel": "Konfigurationsquelle:",
    "receipt.confirmationLabel": "Bestätigung:",
    "receipt.confirmed": "Tatsächlicher Aufruf für diesen Durchgang bestätigt",
    "receipt.unconfirmed": "Nicht bestätigt",
    "receipt.revision": "Revision {{revision}}",
    "receipt.elapsed": "Dauer: {{time}}",
    "receipt.seconds": "{{value}} s",
    "receipt.requestLabel": "In diesem Durchgang angefordert:",
    "receipt.effectiveLabel": "Vom Anbieter tatsächlich verwendet:",
    "receipt.maxTokens": "Bis zu {{count}} Ausgabetokens",
    "receipt.effort": "Denkintensität: {{value}}",
    "receipt.temperature": "Temperatur: {{value}}",
    "receipt.extraCount": "{{count}} weitere Parameter",
    "receipt.effort.off": "Aus",
    "receipt.effort.low": "Niedrig",
    "receipt.effort.high": "Hoch",
    "receipt.effort.max": "Maximal",
    "receipt.source.product": "Produktvorgabe",
    "receipt.source.tenant": "Konfiguration der Organisation",
    "receipt.source.platformDefaults": "Plattformvorgaben",
    "receipt.source.explicit": "Für diesen Aufruf festgelegt",
    "receipt.source.saved": "Gespeicherte Einstellungen",
    "receipt.source.default": "Standardprofil",
    "modelMode.native.label": "Native DSH-Unterhaltung",
    "modelMode.native.description": "Der offizielle Agent führt autorisierte Werkzeuge und fortlaufende Unterhaltungen aus",
    "modelMode.native.unavailable": "Die native Ausführung ist vorübergehend nicht verfügbar; versuchen Sie es später erneut",
    "modelMode.account.unavailable": "Dieses Konto ist nicht verfügbar; melden Sie sich erneut an",
    "modelMode.native.dependencies": "Die Abhängigkeiten der nativen Ausführung sind noch nicht bereit",
    "modelMode.dependencies": "Die Ausführungsabhängigkeiten sind noch nicht bereit",
    "modelCapacity.unreadable": "Der Laufzeitstatus des Modellkanals kann derzeit nicht gelesen werden. Die Konfiguration wurde gespeichert, die Anwendung der Modellkapazität ist jedoch nicht bestätigt.",
    "modelCosts.coverage": "Der Verlauf umfasst nur Datensätze, die beim Aktivieren der Kostenverwaltung noch vorhanden waren. Nicht empfangene Nutzungsdaten des Anbieters sind in bekannten Beträgen nicht enthalten."
  },
  "pt-BR": {
    "preview.contentPreview": "Visualização do conteúdo",
    "action.cancel": "Cancelar",
    "action.delete": "Excluir",
    "action.confirm": "Confirmar",
    "action.close": "Fechar",
    "action.reload": "Recarregar",
    "action.backChat": "Voltar à conversa",
    "page.loading": "Carregando a página…",
    "page.failed": "Não foi possível carregar a página. Tente novamente. Antes de atualizar, confirme que não há alterações não salvas.",
    "page.preserveReload": "Salvar rascunhos e recarregar",
    "notification.close": "Dispensar notificação",
    "asset.navOpen": "Abrir navegação",
    "asset.navClose": "Fechar navegação",
    "asset.search": "Buscar recursos",
    "asset.placeholder": "Buscar por nome, descrição ou categoria",
    "asset.layout": "Modo de exibição",
    "asset.cards": "Cartões",
    "asset.list": "Lista",
    "asset.description": "Ver conteúdo e instruções",
    "icon.box": "Recurso",
    "icon.layers": "Camadas",
    "icon.database": "Dados",
    "icon.shield": "Proteção",
    "icon.file": "Documento",
    "icon.message": "Conversa",
    "icon.sparkle": "Inteligência",
    "icon.user": "Usuário",
    "icon.zap": "Automação",
    "icon.book": "Conhecimento",
    "icon.search": "Busca",
    "icon.send": "Enviar",
    "icon.mic": "Voz",
    "icon.hospital": "Instituição de saúde",
    "icon.medicine": "Medicamento",
    "icon.stethoscope": "Diagnóstico e tratamento",
    "icon.scale": "Regulamentações",
    "icon.clipboard": "Lista de verificação",
    "icon.chart": "Estatísticas",
    "icon.workflow": "Conexões",
    "icon.plug": "Plugin",
    "icon.settings": "Configuração",
    "icon.globe": "Site",
    "icon.folder": "Materiais",
    "icon.archive": "Arquivo",
    "icon.calendar": "Data",
    "icon.calculator": "Cálculo",
    "icon.bell": "Lembrete",
    "icon.scan": "Reconhecimento",
    "icon.briefcase": "Trabalho",
    "icon.receipt": "Custo",
    "icon.map": "Região",
    "icon.code": "Desenvolvimento",
    "icon.terminal": "Diagnóstico",
    "icon.flask": "Testes",
    "icon.heart": "Saúde",
    "icon.bot": "Bot",
    "copy.block.aria": "Copiar este bloco de texto",
    "copy.action": "Copiar",
    "copy.done": "Copiado",
    "copy.failedSelected": "Falha ao copiar. O texto está selecionado; copie-o manualmente.",
    "copy.failedManual": "Falha ao copiar. Selecione e copie o texto manualmente.",
    "preview.title": "Visualizar original",
    "preview.footer": "Veja o original; resultados e originais são mantidos separadamente.",
    "preview.download": "Baixar original",
    "preview.loading": "Carregando original…",
    "preview.originalLabel": "Original",
    "preview.textLimit": "Exibindo os primeiros 120000 caracteres. Baixe o original completo.",
    "preview.sheetLabel": "Planilha original",
    "preview.previousSection": "Trecho anterior",
    "preview.nextSection": "Próximo trecho",
    "preview.sheetRange": "Intervalo original {{range}}; primeiras 28 colunas. Fórmulas originais, sem recalcular.",
    "preview.wordHint": "Visualização de texto e tabelas do Word; baixe para ver o layout original.",
    "preview.tableTitle": "Tabela original {{number}}",
    "preview.wordLimit": "Somente este trecho e as primeiras 10 tabelas, até 50 linhas por tabela. Baixe o original completo.",
    "preview.unsupported": "Visualização indisponível para este formato. Baixe o original.",
    "preview.failed": "Falha ao carregar original",
    "preview.retry": "Tentar novamente",
    "preview.pdfRetry": "Tentar esta página novamente",
    "preview.previousPage": "Página anterior",
    "preview.nextPage": "Próxima página",
    "preview.pageLoading": "Carregando página {{number}}…",
    "preview.pageAria": "Página PDF {{number}} de {{total}}",
    "preview.pdfFailed": "Falha ao carregar página PDF. Tente novamente.",
    "preview.pageCounter": "{{number}} / {{total}}",
    "preview.readOnlyPdf": "PDF somente leitura",
    "preview.readOnlyFile": "Arquivo somente leitura",
    "preview.openHint": "Abra a visualização compartilhada ou baixe o original.",
    "preview.open": "Abrir visualização",
    "preview.bytesFailed": "Falha ao ler bytes originais",
    "preview.noBytes": "A visualização não retornou bytes originais",
    "preview.sheetIncomplete": "Visualização da planilha incompleta",
    "preview.responseIncomplete": "Resposta do serviço incompleta",
    "preview.rangeLimit": "{{range}} (até as primeiras {{rows}} linhas)",
    "preview.downloadNoBytes": "O download não retornou bytes",
    "preview.invalidFileId": "Referência de arquivo inválida",
    "preview.invalidFileName": "Nome de arquivo inválido",
    "fileInput.heading": "{{title}} · {{method}}",
    "fileInput.defaultLoading": "Lendo o método padrão",
    "fileInput.governanceHint": "Execute o processamento profissional aqui. Configure métodos e padrões diários na visão de governança.",
    "fileInput.revisions": "Carregado {{version}} · Configuração {{revision}}",
    "fileInput.unread": "Não lido",
    "fileInput.configLoading": "Lendo configuração",
    "fileInput.configUnavailable": "O serviço de configuração não está conectado",
    "fileInput.notReady": "O plugin ainda não está pronto",
    "fileInput.tenantDisabled": "Não habilitado para este locatário",
    "fileInput.methodDisabled": "O método atual não está habilitado",
    "fileInput.action": "Ação de processamento",
    "fileInput.pick": "Escolher arquivo",
    "fileInput.noFile": "Nenhum arquivo selecionado",
    "fileInput.fileAria": "Arquivo a processar",
    "fileInput.remove": "Remover arquivo",
    "fileInput.preview": "Prévia do arquivo",
    "fileInput.advanced": "Caminho do servidor e processamento avançado",
    "fileInput.authorizedPath": "Caminho de arquivo autorizado",
    "fileInput.path": "Caminho do arquivo",
    "fileInput.pathPlaceholder": "Somente arquivos acessíveis à conta atual",
    "fileInput.content": "Conteúdo a gravar",
    "fileInput.format": "Formato de destino",
    "fileInput.permissionHint": "O servidor verifica as permissões de caminho e gravação. Gravação e conversão só são executadas após clicar em Iniciar processamento.",
    "fileInput.nativeOnly": "Esta ação usa o método nativo. Mude para o método nativo.",
    "fileInput.limits": "{{formats}} · Máximo de {{maxMB}} MB. Arquivos não são adicionados automaticamente ao espaço pessoal.",
    "fileInput.running": "Processando…",
    "fileInput.run": "Iniciar processamento",
    "fileInput.cancel": "Parar de esperar",
    "fileInput.refresh": "Atualizar status",
    "fileInput.pathRequired": "Esta ação exige um caminho do servidor. Remova o arquivo ou altere a ação.",
    "fileInput.savedHint": "Usando configurações salvas; esta seleção não altera os padrões.",
    "fileInput.results": "Resultados do processamento",
    "fileInput.resultSummary": "{{filename}} · {{engine}} · {{elapsed}} ms · {{time}}",
    "fileInput.noEngine": "O servidor não forneceu um recibo do método",
    "fileInput.noText": "Nenhum texto retornado. Expanda a estrutura completa para consultar.",
    "fileInput.download": "Baixar resultado completo",
    "fileInput.structure": "Versão e estrutura completa",
    "fileInput.emptyResults": "Escolha um arquivo e execute o processamento para ver o resultado real do método atual.",
    "fileInput.otherResults": "Resultados de outros métodos · {{method}}",
    "fileInput.loadFailed": "Falha na leitura",
    "fileInput.readFailed": "Não foi possível ler o arquivo",
    "fileInput.runFailed": "Falha no processamento",
    "fileInput.cancelled": "Espera interrompida. Resultados atrasados não serão exibidos.",
    "fileInput.unsupported": "Tipo de arquivo não compatível",
    "fileInput.tooLarge": "O arquivo excede {{maxMB}} MB",
    "receipt.none": "Nenhum registro de uso do modelo foi mantido neste turno.",
    "receipt.unresolved": "Modelo resolvido não registrado",
    "receipt.providerMissing": "O provedor não informou",
    "receipt.unknown": "Não registrado",
    "receipt.requested": " (solicitado: {{model}})",
    "receipt.modelLabel": "Modelo usado:",
    "receipt.providerLabel": "Provedor real:",
    "receipt.sourceLabel": "Origem da configuração:",
    "receipt.confirmationLabel": "Confirmação:",
    "receipt.confirmed": "Chamada real confirmada neste turno",
    "receipt.unconfirmed": "Não foi possível confirmar",
    "receipt.revision": "Revisão {{revision}}",
    "receipt.elapsed": "Tempo: {{time}}",
    "receipt.seconds": "{{value}} s",
    "receipt.requestLabel": "Solicitação deste turno:",
    "receipt.effectiveLabel": "Uso real do provedor:",
    "receipt.maxTokens": "Até {{count}} tokens de saída",
    "receipt.effort": "Intensidade de raciocínio: {{value}}",
    "receipt.temperature": "Temperatura: {{value}}",
    "receipt.extraCount": "{{count}} parâmetros adicionais",
    "receipt.effort.off": "Desativada",
    "receipt.effort.low": "Baixa",
    "receipt.effort.high": "Alta",
    "receipt.effort.max": "Máxima",
    "receipt.source.product": "Configuração predefinida do produto",
    "receipt.source.tenant": "Configuração da organização",
    "receipt.source.platformDefaults": "Padrões da plataforma",
    "receipt.source.explicit": "Especificado para esta chamada",
    "receipt.source.saved": "Configurações salvas",
    "receipt.source.default": "Perfil padrão",
    "modelMode.native.label": "Conversa nativa do DSH",
    "modelMode.native.description": "O Agent oficial executa ferramentas autorizadas e conversas persistentes",
    "modelMode.native.unavailable": "A execução nativa está temporariamente indisponível; tente mais tarde",
    "modelMode.account.unavailable": "Esta conta está indisponível; entre novamente",
    "modelMode.native.dependencies": "As dependências da execução nativa ainda não estão prontas",
    "modelMode.dependencies": "As dependências de execução ainda não estão prontas",
    "modelCapacity.unreadable": "Não é possível ler o estado de execução do canal de modelos. A configuração foi salva, mas não foi confirmado que a capacidade do modelo entrou em vigor.",
    "modelCosts.coverage": "O histórico inclui apenas os registros ainda mantidos quando a gestão de custos foi ativada. O uso do provedor que não foi recebido fica fora dos valores conhecidos."
  },
  "ja": {
    "preview.contentPreview": "内容プレビュー",
    "action.cancel": "キャンセル",
    "action.delete": "削除",
    "action.confirm": "確認",
    "action.close": "閉じる",
    "action.reload": "再読み込み",
    "action.backChat": "チャットに戻る",
    "page.loading": "ページを読み込み中…",
    "page.failed": "ページを読み込めませんでした。もう一度お試しください。再読み込みする前に、未保存の内容がないことを確認してください。",
    "page.preserveReload": "下書きを保存して再読み込み",
    "notification.close": "通知を閉じる",
    "asset.navOpen": "ナビゲーションを開く",
    "asset.navClose": "ナビゲーションを閉じる",
    "asset.search": "機能を検索",
    "asset.placeholder": "名前、説明、カテゴリで検索",
    "asset.layout": "表示形式",
    "asset.cards": "カード",
    "asset.list": "リスト",
    "asset.description": "内容と利用方法を確認",
    "icon.box": "機能",
    "icon.layers": "レイヤー",
    "icon.database": "データ",
    "icon.shield": "保護",
    "icon.file": "ドキュメント",
    "icon.message": "チャット",
    "icon.sparkle": "インテリジェンス",
    "icon.user": "ユーザー",
    "icon.zap": "自動化",
    "icon.book": "ナレッジ",
    "icon.search": "検索",
    "icon.send": "送信",
    "icon.mic": "音声",
    "icon.hospital": "医療機関",
    "icon.medicine": "医薬品",
    "icon.stethoscope": "診療",
    "icon.scale": "規制",
    "icon.clipboard": "チェックリスト",
    "icon.chart": "統計",
    "icon.workflow": "連携",
    "icon.plug": "プラグイン",
    "icon.settings": "設定",
    "icon.globe": "ウェブサイト",
    "icon.folder": "資料",
    "icon.archive": "アーカイブ",
    "icon.calendar": "日付",
    "icon.calculator": "計算",
    "icon.bell": "通知",
    "icon.scan": "認識",
    "icon.briefcase": "仕事",
    "icon.receipt": "費用",
    "icon.map": "地域",
    "icon.code": "開発",
    "icon.terminal": "診断",
    "icon.flask": "テスト",
    "icon.heart": "健康",
    "icon.bot": "ボット",
    "copy.block.aria": "このテキストブロックをコピー",
    "copy.action": "コピー",
    "copy.done": "コピーしました",
    "copy.failedSelected": "コピーに失敗しました。テキストを選択済みです。手動でコピーしてください。",
    "copy.failedManual": "コピーに失敗しました。テキストを選択して手動でコピーしてください。",
    "preview.title": "原本プレビュー",
    "preview.footer": "元のファイルを表示します。整理結果と原本は別々に保持します。",
    "preview.download": "原本をダウンロード",
    "preview.loading": "原本を読み込み中…",
    "preview.originalLabel": "原本",
    "preview.textLimit": "先頭120000文字を表示しています。全文は原本をダウンロードしてください。",
    "preview.sheetLabel": "原本のワークシート",
    "preview.previousSection": "前の部分",
    "preview.nextSection": "次の部分",
    "preview.sheetRange": "原本の範囲 {{range}}、先頭28列を表示。数式は元の式のまま、再計算しません。",
    "preview.wordHint": "Word本文と表をプレビューします。元のレイアウトはダウンロードして確認してください。",
    "preview.tableTitle": "原表 {{number}}",
    "preview.wordLimit": "この本文部分と先頭10表、各表先頭50行のみ表示します。全文は原本をダウンロードしてください。",
    "preview.unsupported": "この形式はブラウザーでプレビューできません。原本をダウンロードしてください。",
    "preview.failed": "原本の読み込みに失敗しました",
    "preview.retry": "再試行",
    "preview.pdfRetry": "このページを再試行",
    "preview.previousPage": "前のページ",
    "preview.nextPage": "次のページ",
    "preview.pageLoading": "{{number}}ページを読み込み中…",
    "preview.pageAria": "PDF {{total}}ページ中{{number}}ページ",
    "preview.pdfFailed": "PDFページの読み込みに失敗しました。再試行してください。",
    "preview.pageCounter": "{{number}} / {{total}}",
    "preview.readOnlyPdf": "読み取り専用PDFプレビュー",
    "preview.readOnlyFile": "読み取り専用ファイルプレビュー",
    "preview.openHint": "共通プレビューを開くか原本をダウンロードできます。",
    "preview.open": "プレビューを開く",
    "preview.bytesFailed": "原本のバイト読み込みに失敗しました",
    "preview.noBytes": "プレビューが原本のバイトを返しませんでした",
    "preview.sheetIncomplete": "ワークシートのプレビューが不完全です",
    "preview.responseIncomplete": "プレビューサービスの応答が不完全です",
    "preview.rangeLimit": "{{range}}（先頭{{rows}}行まで）",
    "preview.downloadNoBytes": "ダウンロードがファイルのバイトを返しませんでした",
    "preview.invalidFileId": "ファイル参照が無効です",
    "preview.invalidFileName": "ファイル名が無効です",
    "fileInput.heading": "{{title}} · {{method}}",
    "fileInput.defaultLoading": "既定のメソッドを読み込み中",
    "fileInput.governanceHint": "ここで専門処理を実行します。メソッドの有効化と日常の既定値はガバナンス概要で設定します。",
    "fileInput.revisions": "読込 {{version}} · 設定 {{revision}}",
    "fileInput.unread": "未読込",
    "fileInput.configLoading": "設定を読み込み中",
    "fileInput.configUnavailable": "設定サービスに未接続です",
    "fileInput.notReady": "プラグインの準備ができていません",
    "fileInput.tenantDisabled": "このテナントでは無効です",
    "fileInput.methodDisabled": "現在のメソッドは無効です",
    "fileInput.action": "処理操作",
    "fileInput.pick": "ファイルを選択",
    "fileInput.noFile": "ファイル未選択",
    "fileInput.fileAria": "処理するファイル",
    "fileInput.remove": "ファイルを削除",
    "fileInput.preview": "ファイルプレビュー",
    "fileInput.advanced": "サーバーパスと詳細処理",
    "fileInput.authorizedPath": "許可済みのファイルパス",
    "fileInput.path": "ファイルパス",
    "fileInput.pathPlaceholder": "現在のアカウントがアクセスできるファイルのみ",
    "fileInput.content": "書き込む内容",
    "fileInput.format": "出力形式",
    "fileInput.permissionHint": "パスと書込権限はサーバーが確認します。書込みと変換は「処理を開始」を押した後にのみ実行します。",
    "fileInput.nativeOnly": "この操作はネイティブメソッド用です。ネイティブメソッドに切り替えてください。",
    "fileInput.limits": "{{formats}} · 最大 {{maxMB}} MB。ファイルは個人スペースに自動追加されません。",
    "fileInput.running": "処理中…",
    "fileInput.run": "処理を開始",
    "fileInput.cancel": "待機を停止",
    "fileInput.refresh": "状態を更新",
    "fileInput.pathRequired": "この操作にはサーバーパスが必要です。ファイルを削除するか操作を変更してください。",
    "fileInput.savedHint": "保存済み設定を使用します。この選択では既定値を変更しません。",
    "fileInput.results": "処理結果",
    "fileInput.resultSummary": "{{filename}} · {{engine}} · {{elapsed}} ms · {{time}}",
    "fileInput.noEngine": "バックエンドからメソッドの受領情報が返されませんでした",
    "fileInput.noText": "テキストが返されませんでした。完全な構造を展開して確認してください。",
    "fileInput.download": "完全な結果をダウンロード",
    "fileInput.structure": "バージョンと完全な構造",
    "fileInput.emptyResults": "ファイルを選択して実行すると、現在のメソッドの実際の結果が表示されます。",
    "fileInput.otherResults": "他のメソッドの結果 · {{method}}",
    "fileInput.loadFailed": "読込みに失敗しました",
    "fileInput.readFailed": "ファイルを読み込めません",
    "fileInput.runFailed": "処理に失敗しました",
    "fileInput.cancelled": "待機を停止しました。遅れて届いた結果は表示しません。",
    "fileInput.unsupported": "未対応のファイル形式です",
    "fileInput.tooLarge": "ファイルが {{maxMB}} MB を超えています",
    "receipt.none": "このターンのモデル使用記録は残っていません。",
    "receipt.unresolved": "解決されたモデルは未記録",
    "receipt.providerMissing": "プロバイダーからの報告なし",
    "receipt.unknown": "未記録",
    "receipt.requested": "（要求：{{model}}）",
    "receipt.modelLabel": "使用モデル：",
    "receipt.providerLabel": "実際の提供元：",
    "receipt.sourceLabel": "設定の取得元：",
    "receipt.confirmationLabel": "結果の確認：",
    "receipt.confirmed": "このターンの実際の呼び出しを確認済み",
    "receipt.unconfirmed": "確認できませんでした",
    "receipt.revision": "リビジョン {{revision}}",
    "receipt.elapsed": "所要時間 {{time}}",
    "receipt.seconds": "{{value}} 秒",
    "receipt.requestLabel": "このターンの要求：",
    "receipt.effectiveLabel": "プロバイダーが実際に使用：",
    "receipt.maxTokens": "最大出力 {{count}} トークン",
    "receipt.effort": "推論強度 {{value}}",
    "receipt.temperature": "温度 {{value}}",
    "receipt.extraCount": "その他 {{count}} 個のパラメーター",
    "receipt.effort.off": "無効",
    "receipt.effort.low": "低",
    "receipt.effort.high": "高",
    "receipt.effort.max": "最大",
    "receipt.source.product": "製品の初期設定",
    "receipt.source.tenant": "組織の設定",
    "receipt.source.platformDefaults": "プラットフォームの既定設定",
    "receipt.source.explicit": "今回の呼び出しで指定",
    "receipt.source.saved": "保存済みの設定",
    "receipt.source.default": "既定のプロファイル",
    "modelMode.native.label": "DSHネイティブ会話",
    "modelMode.native.description": "公式Agentが許可されたツールと継続的な会話を実行します",
    "modelMode.native.unavailable": "ネイティブ実行を一時的に利用できません。後でもう一度お試しください",
    "modelMode.account.unavailable": "このアカウントは利用できません。再度ログインしてください",
    "modelMode.native.dependencies": "ネイティブ実行の依存機能がまだ準備できていません",
    "modelMode.dependencies": "実行の依存機能がまだ準備できていません",
    "modelCapacity.unreadable": "モデルチャネルの実行状態を現在読み取れません。設定は保存されましたが、モデル容量の適用は未確認です。",
    "modelCosts.coverage": "履歴には、コスト管理の有効化時点で保持されていた記録のみが含まれます。受信していないプロバイダー使用量は既知の金額に含まれません。"
  },
  "ru": {
    "preview.contentPreview": "Просмотр содержимого",
    "action.cancel": "Отмена",
    "action.delete": "Удалить",
    "action.confirm": "Подтвердить",
    "action.close": "Закрыть",
    "action.reload": "Перезагрузить",
    "action.backChat": "Вернуться к диалогу",
    "page.loading": "Загрузка страницы…",
    "page.failed": "Не удалось загрузить страницу. Повторите попытку. Перед обновлением убедитесь, что у вас нет несохранённых изменений.",
    "page.preserveReload": "Сохранить черновики и перезагрузить",
    "notification.close": "Скрыть уведомление",
    "asset.navOpen": "Открыть навигацию",
    "asset.navClose": "Закрыть навигацию",
    "asset.search": "Поиск возможностей",
    "asset.placeholder": "Поиск по названию, описанию или категории",
    "asset.layout": "Режим отображения",
    "asset.cards": "Карточки",
    "asset.list": "Список",
    "asset.description": "Просмотреть содержимое и инструкции",
    "icon.box": "Возможность",
    "icon.layers": "Слои",
    "icon.database": "Данные",
    "icon.shield": "Защита",
    "icon.file": "Документ",
    "icon.message": "Диалог",
    "icon.sparkle": "Интеллект",
    "icon.user": "Пользователь",
    "icon.zap": "Автоматизация",
    "icon.book": "Знания",
    "icon.search": "Поиск",
    "icon.send": "Отправить",
    "icon.mic": "Голос",
    "icon.hospital": "Медицинское учреждение",
    "icon.medicine": "Лекарство",
    "icon.stethoscope": "Диагностика и лечение",
    "icon.scale": "Нормативные акты",
    "icon.clipboard": "Контрольный список",
    "icon.chart": "Статистика",
    "icon.workflow": "Связи",
    "icon.plug": "Плагин",
    "icon.settings": "Настройки",
    "icon.globe": "Веб-сайт",
    "icon.folder": "Материалы",
    "icon.archive": "Архив",
    "icon.calendar": "Дата",
    "icon.calculator": "Расчёт",
    "icon.bell": "Напоминание",
    "icon.scan": "Распознавание",
    "icon.briefcase": "Работа",
    "icon.receipt": "Стоимость",
    "icon.map": "Регион",
    "icon.code": "Разработка",
    "icon.terminal": "Диагностика",
    "icon.flask": "Тестирование",
    "icon.heart": "Здоровье",
    "icon.bot": "Бот",
    "copy.block.aria": "Копировать этот блок текста",
    "copy.action": "Копировать",
    "copy.done": "Скопировано",
    "copy.failedSelected": "Не удалось скопировать. Текст выделен; скопируйте его вручную.",
    "copy.failedManual": "Не удалось скопировать. Выделите текст и скопируйте его вручную.",
    "preview.title": "Просмотр оригинала",
    "preview.footer": "Просмотр исходного файла; результаты обработки и оригиналы хранятся отдельно.",
    "preview.download": "Скачать оригинал",
    "preview.loading": "Загрузка оригинала…",
    "preview.originalLabel": "Оригинал",
    "preview.textLimit": "Первые 120000 символов. Полный оригинал доступен для скачивания.",
    "preview.sheetLabel": "Исходный лист",
    "preview.previousSection": "Предыдущая часть",
    "preview.nextSection": "Следующая часть",
    "preview.sheetRange": "Исходный диапазон {{range}}; первые 28 столбцов. Формулы показаны без пересчёта.",
    "preview.wordHint": "Просмотр текста и таблиц Word; исходная вёрстка доступна при скачивании.",
    "preview.tableTitle": "Исходная таблица {{number}}",
    "preview.wordLimit": "Только эта часть текста и первые 10 таблиц, до 50 строк в каждой. Полный текст — в оригинале.",
    "preview.unsupported": "Формат не поддерживает просмотр в браузере. Скачайте оригинал.",
    "preview.failed": "Не удалось загрузить оригинал",
    "preview.retry": "Повторить",
    "preview.pdfRetry": "Повторить эту страницу",
    "preview.previousPage": "Предыдущая страница",
    "preview.nextPage": "Следующая страница",
    "preview.pageLoading": "Загрузка страницы {{number}}…",
    "preview.pageAria": "PDF: страница {{number}} из {{total}}",
    "preview.pdfFailed": "Не удалось загрузить страницу PDF. Повторите.",
    "preview.pageCounter": "{{number}} / {{total}}",
    "preview.readOnlyPdf": "Просмотр PDF только для чтения",
    "preview.readOnlyFile": "Просмотр файла только для чтения",
    "preview.openHint": "Откройте общий просмотр или скачайте оригинал.",
    "preview.open": "Открыть просмотр",
    "preview.bytesFailed": "Не удалось прочитать байты оригинала",
    "preview.noBytes": "Просмотр не вернул байты оригинала",
    "preview.sheetIncomplete": "Просмотр листа неполон",
    "preview.responseIncomplete": "Ответ сервиса просмотра неполон",
    "preview.rangeLimit": "{{range}} (до первых {{rows}} строк)",
    "preview.downloadNoBytes": "Загрузка не вернула байты файла",
    "preview.invalidFileId": "Недействительная ссылка на файл",
    "preview.invalidFileName": "Недействительное имя файла",
    "fileInput.heading": "{{title}} · {{method}}",
    "fileInput.defaultLoading": "Чтение метода по умолчанию",
    "fileInput.governanceHint": "Здесь выполняется профессиональная обработка. Переключатели методов и повседневные значения по умолчанию задаются в обзоре управления.",
    "fileInput.revisions": "Загружено {{version}} · Конфигурация {{revision}}",
    "fileInput.unread": "Не прочитано",
    "fileInput.configLoading": "Чтение конфигурации",
    "fileInput.configUnavailable": "Служба конфигурации не подключена",
    "fileInput.notReady": "Плагин ещё не готов",
    "fileInput.tenantDisabled": "Не включено для этого арендатора",
    "fileInput.methodDisabled": "Текущий метод не включён",
    "fileInput.action": "Действие обработки",
    "fileInput.pick": "Выбрать файл",
    "fileInput.noFile": "Файл не выбран",
    "fileInput.fileAria": "Файл для обработки",
    "fileInput.remove": "Убрать файл",
    "fileInput.preview": "Предпросмотр файла",
    "fileInput.advanced": "Путь сервера и расширенная обработка",
    "fileInput.authorizedPath": "Разрешённый путь к файлу",
    "fileInput.path": "Путь к файлу",
    "fileInput.pathPlaceholder": "Только файлы, доступные текущей учётной записи",
    "fileInput.content": "Содержимое для записи",
    "fileInput.format": "Целевой формат",
    "fileInput.permissionHint": "Сервер проверяет права на путь и запись. Запись и преобразование выполняются только после нажатия «Начать обработку».",
    "fileInput.nativeOnly": "Это действие использует встроенный метод. Переключитесь на встроенный метод.",
    "fileInput.limits": "{{formats}} · Не более {{maxMB}} МБ. Файлы не добавляются в личное пространство автоматически.",
    "fileInput.running": "Обработка…",
    "fileInput.run": "Начать обработку",
    "fileInput.cancel": "Прекратить ожидание",
    "fileInput.refresh": "Обновить статус",
    "fileInput.pathRequired": "Для этого действия нужен путь сервера. Уберите файл или измените действие.",
    "fileInput.savedHint": "Используются сохранённые настройки; этот выбор не меняет значения по умолчанию.",
    "fileInput.results": "Результаты обработки",
    "fileInput.resultSummary": "{{filename}} · {{engine}} · {{elapsed}} ms · {{time}}",
    "fileInput.noEngine": "Сервер не предоставил подтверждение метода",
    "fileInput.noText": "Текст не возвращён. Разверните полную структуру для просмотра.",
    "fileInput.download": "Скачать полный результат",
    "fileInput.structure": "Версия и полная структура",
    "fileInput.emptyResults": "Выберите файл и запустите обработку, чтобы увидеть фактический результат текущего метода.",
    "fileInput.otherResults": "Результаты других методов · {{method}}",
    "fileInput.loadFailed": "Ошибка чтения",
    "fileInput.readFailed": "Невозможно прочитать файл",
    "fileInput.runFailed": "Ошибка обработки",
    "fileInput.cancelled": "Ожидание прекращено. Поздние результаты не будут показаны.",
    "fileInput.unsupported": "Тип файла не поддерживается",
    "fileInput.tooLarge": "Файл превышает {{maxMB}} МБ",
    "receipt.none": "Для этого хода не сохранена запись об использовании модели.",
    "receipt.unresolved": "Определённая модель не записана",
    "receipt.providerMissing": "Поставщик не сообщил",
    "receipt.unknown": "Не записано",
    "receipt.requested": " (запрошено: {{model}})",
    "receipt.modelLabel": "Использованная модель:",
    "receipt.providerLabel": "Фактический поставщик:",
    "receipt.sourceLabel": "Источник конфигурации:",
    "receipt.confirmationLabel": "Подтверждение:",
    "receipt.confirmed": "Фактический вызов в этом ходе подтверждён",
    "receipt.unconfirmed": "Не удалось подтвердить",
    "receipt.revision": "Редакция {{revision}}",
    "receipt.elapsed": "Время: {{time}}",
    "receipt.seconds": "{{value}} с",
    "receipt.requestLabel": "Запрос этого хода:",
    "receipt.effectiveLabel": "Фактически использовано поставщиком:",
    "receipt.maxTokens": "До {{count}} выходных токенов",
    "receipt.effort": "Уровень рассуждений: {{value}}",
    "receipt.temperature": "Температура: {{value}}",
    "receipt.extraCount": "Дополнительные параметры: {{count}}",
    "receipt.effort.off": "Выключено",
    "receipt.effort.low": "Низкий",
    "receipt.effort.high": "Высокий",
    "receipt.effort.max": "Максимальный",
    "receipt.source.product": "Предустановленная конфигурация продукта",
    "receipt.source.tenant": "Конфигурация организации",
    "receipt.source.platformDefaults": "Настройки платформы по умолчанию",
    "receipt.source.explicit": "Указано для этого вызова",
    "receipt.source.saved": "Сохранённые настройки",
    "receipt.source.default": "Профиль по умолчанию",
    "modelMode.native.label": "Нативный диалог DSH",
    "modelMode.native.description": "Официальный Agent выполняет разрешённые инструменты и продолжительные диалоги",
    "modelMode.native.unavailable": "Нативное выполнение временно недоступно; повторите попытку позже",
    "modelMode.account.unavailable": "Эта учётная запись недоступна; войдите снова",
    "modelMode.native.dependencies": "Зависимости нативного выполнения ещё не готовы",
    "modelMode.dependencies": "Зависимости выполнения ещё не готовы",
    "modelCapacity.unreadable": "Состояние выполнения канала моделей сейчас недоступно для чтения. Конфигурация сохранена, но применение ёмкости модели не подтверждено.",
    "modelCosts.coverage": "История содержит только записи, сохранившиеся на момент включения управления затратами. Неполученные данные об использовании поставщика не включаются в известные суммы."
  },
  "ar": {
    "preview.contentPreview": "معاينة المحتوى",
    "action.cancel": "إلغاء",
    "action.delete": "حذف",
    "action.confirm": "تأكيد",
    "action.close": "إغلاق",
    "action.reload": "إعادة التحميل",
    "action.backChat": "العودة إلى المحادثة",
    "page.loading": "جارٍ تحميل الصفحة…",
    "page.failed": "تعذّر تحميل الصفحة. يُرجى المحاولة مرة أخرى. تأكّد من عدم وجود تغييرات غير محفوظة قبل تحديث الصفحة.",
    "page.preserveReload": "حفظ المسودات وإعادة التحميل",
    "notification.close": "إخفاء الإشعار",
    "asset.navOpen": "فتح التنقل",
    "asset.navClose": "إغلاق التنقل",
    "asset.search": "البحث عن الإمكانات",
    "asset.placeholder": "ابحث بالاسم أو الوصف أو الفئة",
    "asset.layout": "طريقة العرض",
    "asset.cards": "بطاقات",
    "asset.list": "قائمة",
    "asset.description": "عرض المحتوى وإرشادات الاستخدام",
    "icon.box": "إمكانات",
    "icon.layers": "طبقات",
    "icon.database": "بيانات",
    "icon.shield": "حماية",
    "icon.file": "مستند",
    "icon.message": "محادثة",
    "icon.sparkle": "ذكاء",
    "icon.user": "مستخدم",
    "icon.zap": "أتمتة",
    "icon.book": "معرفة",
    "icon.search": "بحث",
    "icon.send": "إرسال",
    "icon.mic": "صوت",
    "icon.hospital": "مؤسسة رعاية صحية",
    "icon.medicine": "دواء",
    "icon.stethoscope": "تشخيص وعلاج",
    "icon.scale": "لوائح",
    "icon.clipboard": "قائمة تحقق",
    "icon.chart": "إحصاءات",
    "icon.workflow": "اتصالات",
    "icon.plug": "إضافة",
    "icon.settings": "إعدادات",
    "icon.globe": "موقع إلكتروني",
    "icon.folder": "مواد",
    "icon.archive": "أرشيف",
    "icon.calendar": "تاريخ",
    "icon.calculator": "حساب",
    "icon.bell": "تذكير",
    "icon.scan": "تعرّف",
    "icon.briefcase": "عمل",
    "icon.receipt": "تكلفة",
    "icon.map": "منطقة",
    "icon.code": "تطوير",
    "icon.terminal": "تشخيص",
    "icon.flask": "اختبار",
    "icon.heart": "صحة",
    "icon.bot": "روبوت",
    "copy.block.aria": "نسخ كتلة النص هذه",
    "copy.action": "نسخ",
    "copy.done": "تم النسخ",
    "copy.failedSelected": "تعذّر النسخ. تم تحديد النص؛ انسخه يدويًا.",
    "copy.failedManual": "تعذّر النسخ. حدّد النص وانسخه يدويًا.",
    "preview.title": "معاينة الأصل",
    "preview.footer": "عرض الملف الأصلي؛ تُحفظ النتائج المعالجة والأصول بشكل منفصل.",
    "preview.download": "تنزيل الأصل",
    "preview.loading": "جارٍ تحميل الأصل…",
    "preview.originalLabel": "الأصل",
    "preview.textLimit": "تُعرض أول 120000 حرف. نزّل الأصل الكامل للاطلاع عليه.",
    "preview.sheetLabel": "ورقة العمل الأصلية",
    "preview.previousSection": "الجزء السابق",
    "preview.nextSection": "الجزء التالي",
    "preview.sheetRange": "النطاق الأصلي {{range}}؛ أول 28 عمودًا. تُعرض الصيغ الأصلية دون إعادة حساب.",
    "preview.wordHint": "معاينة نص Word والجداول؛ نزّل الملف لعرض التخطيط الأصلي.",
    "preview.tableTitle": "الجدول الأصلي {{number}}",
    "preview.wordLimit": "يُعرض هذا الجزء وأول 10 جداول، حتى 50 صفًا لكل جدول. نزّل الأصل للمحتوى الكامل.",
    "preview.unsupported": "المعاينة غير متاحة لهذا التنسيق. نزّل الأصل.",
    "preview.failed": "تعذر تحميل الأصل",
    "preview.retry": "إعادة المحاولة",
    "preview.pdfRetry": "إعادة محاولة هذه الصفحة",
    "preview.previousPage": "الصفحة السابقة",
    "preview.nextPage": "الصفحة التالية",
    "preview.pageLoading": "جارٍ تحميل الصفحة {{number}}…",
    "preview.pageAria": "PDF الصفحة {{number}} من {{total}}",
    "preview.pdfFailed": "تعذر تحميل صفحة PDF. أعد المحاولة.",
    "preview.pageCounter": "{{number}} / {{total}}",
    "preview.readOnlyPdf": "معاينة PDF للقراءة فقط",
    "preview.readOnlyFile": "معاينة الملف للقراءة فقط",
    "preview.openHint": "افتح نافذة المعاينة المشتركة أو نزّل الأصل.",
    "preview.open": "فتح المعاينة",
    "preview.bytesFailed": "تعذرت قراءة بايتات الأصل",
    "preview.noBytes": "لم تُرجع المعاينة بايتات الأصل",
    "preview.sheetIncomplete": "معاينة ورقة العمل غير مكتملة",
    "preview.responseIncomplete": "استجابة خدمة المعاينة غير مكتملة",
    "preview.rangeLimit": "{{range}} (حتى أول {{rows}} صفًا)",
    "preview.downloadNoBytes": "لم يُرجع التنزيل بايتات الملف",
    "preview.invalidFileId": "مرجع الملف غير صالح",
    "preview.invalidFileName": "اسم الملف غير صالح",
    "fileInput.heading": "{{title}} · {{method}}",
    "fileInput.defaultLoading": "جارٍ قراءة الطريقة الافتراضية",
    "fileInput.governanceHint": "نفّذ المعالجة المتخصصة هنا. اضبط تفعيل الطرق والإعدادات الافتراضية اليومية في نظرة الحوكمة العامة.",
    "fileInput.revisions": "المحمّل {{version}} · الإعداد {{revision}}",
    "fileInput.unread": "لم تُقرأ",
    "fileInput.configLoading": "جارٍ قراءة الإعدادات",
    "fileInput.configUnavailable": "خدمة الإعدادات غير متصلة",
    "fileInput.notReady": "الإضافة غير جاهزة",
    "fileInput.tenantDisabled": "غير مفعّل لهذا المستأجر",
    "fileInput.methodDisabled": "الطريقة الحالية غير مفعّلة",
    "fileInput.action": "إجراء المعالجة",
    "fileInput.pick": "اختيار ملف",
    "fileInput.noFile": "لم يتم اختيار ملف",
    "fileInput.fileAria": "الملف المراد معالجته",
    "fileInput.remove": "إزالة الملف",
    "fileInput.preview": "معاينة الملف",
    "fileInput.advanced": "مسار الخادم والمعالجة المتقدمة",
    "fileInput.authorizedPath": "مسار الملف المصرّح به",
    "fileInput.path": "مسار الملف",
    "fileInput.pathPlaceholder": "الملفات التي يحق للحساب الحالي الوصول إليها فقط",
    "fileInput.content": "المحتوى المراد كتابته",
    "fileInput.format": "الصيغة المستهدفة",
    "fileInput.permissionHint": "يتحقق الخادم من أذونات المسار والكتابة. لا تبدأ الكتابة والتحويل إلا بعد النقر على بدء المعالجة.",
    "fileInput.nativeOnly": "يستخدم هذا الإجراء الطريقة الأصلية. انتقل إلى الطريقة الأصلية.",
    "fileInput.limits": "{{formats}} · الحد الأقصى {{maxMB}} ميغابايت. لا تُضاف الملفات تلقائياً إلى مساحتك الشخصية.",
    "fileInput.running": "جارٍ المعالجة…",
    "fileInput.run": "بدء المعالجة",
    "fileInput.cancel": "إيقاف الانتظار",
    "fileInput.refresh": "تحديث الحالة",
    "fileInput.pathRequired": "يتطلب هذا الإجراء مساراً على الخادم. أزل الملف أو غيّر الإجراء.",
    "fileInput.savedHint": "تُستخدم الإعدادات المحفوظة؛ لا يغيّر هذا الاختيار القيم الافتراضية.",
    "fileInput.results": "نتائج المعالجة",
    "fileInput.resultSummary": "{{filename}} · {{engine}} · {{elapsed}} ms · {{time}}",
    "fileInput.noEngine": "لم يقدّم الخادم إيصالاً للطريقة",
    "fileInput.noText": "لم يُرجع نص. وسّع البنية الكاملة للاطلاع عليها.",
    "fileInput.download": "تنزيل النتيجة الكاملة",
    "fileInput.structure": "الإصدار والبنية الكاملة",
    "fileInput.emptyResults": "اختر ملفاً ونفّذ المعالجة لعرض النتيجة الفعلية للطريقة الحالية.",
    "fileInput.otherResults": "نتائج الطرق الأخرى · {{method}}",
    "fileInput.loadFailed": "فشلت القراءة",
    "fileInput.readFailed": "تعذّرت قراءة الملف",
    "fileInput.runFailed": "فشلت المعالجة",
    "fileInput.cancelled": "تم إيقاف الانتظار. لن تُعرض النتائج المتأخرة.",
    "fileInput.unsupported": "نوع الملف غير مدعوم",
    "fileInput.tooLarge": "يتجاوز الملف {{maxMB}} ميغابايت",
    "receipt.none": "لم يُحفظ سجل لاستخدام النموذج في هذه الجولة.",
    "receipt.unresolved": "لم يُسجّل النموذج الذي تم حله",
    "receipt.providerMissing": "لم يبلّغ المزوّد",
    "receipt.unknown": "غير مسجّل",
    "receipt.requested": " (المطلوب: {{model}})",
    "receipt.modelLabel": "النموذج المستخدم:",
    "receipt.providerLabel": "المزوّد الفعلي:",
    "receipt.sourceLabel": "مصدر الإعدادات:",
    "receipt.confirmationLabel": "التأكيد:",
    "receipt.confirmed": "تم تأكيد الاستدعاء الفعلي لهذه الجولة",
    "receipt.unconfirmed": "تعذّر التأكيد",
    "receipt.revision": "المراجعة {{revision}}",
    "receipt.elapsed": "الوقت المستغرق: {{time}}",
    "receipt.seconds": "{{value}} ثانية",
    "receipt.requestLabel": "طلب هذه الجولة:",
    "receipt.effectiveLabel": "ما استخدمه المزوّد فعلياً:",
    "receipt.maxTokens": "حتى {{count}} رمز إخراج",
    "receipt.effort": "مستوى الاستدلال: {{value}}",
    "receipt.temperature": "درجة الحرارة: {{value}}",
    "receipt.extraCount": "عدد المعلمات الإضافية: {{count}}",
    "receipt.effort.off": "معطّل",
    "receipt.effort.low": "منخفض",
    "receipt.effort.high": "مرتفع",
    "receipt.effort.max": "أقصى",
    "receipt.source.product": "إعدادات المنتج المسبقة",
    "receipt.source.tenant": "إعدادات المؤسسة",
    "receipt.source.platformDefaults": "الإعدادات الافتراضية للمنصة",
    "receipt.source.explicit": "محدّد لهذا الاستدعاء",
    "receipt.source.saved": "الإعدادات المحفوظة",
    "receipt.source.default": "الملف الافتراضي",
    "modelMode.native.label": "محادثة DSH الأصلية",
    "modelMode.native.description": "ينفّذ Agent الرسمي الأدوات المصرّح بها والمحادثات المستمرة",
    "modelMode.native.unavailable": "التنفيذ الأصلي غير متاح مؤقتاً؛ حاول لاحقاً",
    "modelMode.account.unavailable": "هذا الحساب غير متاح؛ سجّل الدخول مجدداً",
    "modelMode.native.dependencies": "اعتماديات التنفيذ الأصلي ليست جاهزة بعد",
    "modelMode.dependencies": "اعتماديات التنفيذ ليست جاهزة بعد",
    "modelCapacity.unreadable": "تتعذّر حالياً قراءة حالة تشغيل قناة النماذج. حُفظت الإعدادات، لكن لم يتم تأكيد سريان سعة النموذج.",
    "modelCosts.coverage": "يتضمن السجل فقط السجلات التي بقيت محفوظة عند تفعيل إدارة التكاليف. استخدام المزوّد الذي لم يتم استلامه غير مشمول في المبالغ المعروفة."
  },
  "ko": {
    "preview.contentPreview": "콘텐츠 미리 보기",
    "action.cancel": "취소",
    "action.delete": "삭제",
    "action.confirm": "확인",
    "action.close": "닫기",
    "action.reload": "새로고침",
    "action.backChat": "대화로 돌아가기",
    "page.loading": "페이지를 불러오는 중…",
    "page.failed": "페이지를 불러오지 못했습니다. 다시 시도하세요. 새로고침하기 전에 저장하지 않은 내용이 없는지 확인하세요.",
    "page.preserveReload": "초안을 저장하고 새로고침",
    "notification.close": "알림 닫기",
    "asset.navOpen": "탐색 메뉴 열기",
    "asset.navClose": "탐색 메뉴 닫기",
    "asset.search": "기능 검색",
    "asset.placeholder": "이름, 설명 또는 범주 검색",
    "asset.layout": "표시 방식",
    "asset.cards": "카드",
    "asset.list": "목록",
    "asset.description": "내용 및 사용 안내 보기",
    "icon.box": "기능",
    "icon.layers": "계층",
    "icon.database": "데이터",
    "icon.shield": "보호",
    "icon.file": "문서",
    "icon.message": "대화",
    "icon.sparkle": "지능",
    "icon.user": "사용자",
    "icon.zap": "자동화",
    "icon.book": "지식",
    "icon.search": "검색",
    "icon.send": "전송",
    "icon.mic": "음성",
    "icon.hospital": "의료기관",
    "icon.medicine": "의약품",
    "icon.stethoscope": "진료",
    "icon.scale": "규정",
    "icon.clipboard": "점검 목록",
    "icon.chart": "통계",
    "icon.workflow": "연결",
    "icon.plug": "플러그인",
    "icon.settings": "설정",
    "icon.globe": "웹사이트",
    "icon.folder": "자료",
    "icon.archive": "보관",
    "icon.calendar": "날짜",
    "icon.calculator": "계산",
    "icon.bell": "알림",
    "icon.scan": "인식",
    "icon.briefcase": "업무",
    "icon.receipt": "비용",
    "icon.map": "지역",
    "icon.code": "개발",
    "icon.terminal": "진단",
    "icon.flask": "테스트",
    "icon.heart": "건강",
    "icon.bot": "봇",
    "copy.block.aria": "이 텍스트 블록 복사",
    "copy.action": "복사",
    "copy.done": "복사됨",
    "copy.failedSelected": "복사에 실패했습니다. 텍스트가 선택되어 있으니 직접 복사하세요.",
    "copy.failedManual": "복사에 실패했습니다. 텍스트를 직접 선택해 복사하세요.",
    "preview.title": "원본 미리 보기",
    "preview.footer": "원본 파일을 봅니다. 정리 결과와 원본은 따로 보관됩니다.",
    "preview.download": "원본 다운로드",
    "preview.loading": "원본 불러오는 중…",
    "preview.originalLabel": "원본",
    "preview.textLimit": "앞 120000자를 표시합니다. 전체 원문은 다운로드하세요.",
    "preview.sheetLabel": "원본 워크시트",
    "preview.previousSection": "이전 구간",
    "preview.nextSection": "다음 구간",
    "preview.sheetRange": "원본 범위 {{range}}, 앞 28열을 표시합니다. 수식은 원래 식이며 재계산하지 않습니다.",
    "preview.wordHint": "Word 본문과 표 미리 보기입니다. 원본 서식은 다운로드하여 확인하세요.",
    "preview.tableTitle": "원본 표 {{number}}",
    "preview.wordLimit": "이 본문 구간과 앞 10개 표, 표당 앞 50행만 표시합니다. 전체 내용은 원본을 다운로드하세요.",
    "preview.unsupported": "이 형식은 브라우저 미리 보기를 지원하지 않습니다. 원본을 다운로드하세요.",
    "preview.failed": "원본을 읽지 못했습니다",
    "preview.retry": "다시 시도",
    "preview.pdfRetry": "현재 페이지 다시 시도",
    "preview.previousPage": "이전 페이지",
    "preview.nextPage": "다음 페이지",
    "preview.pageLoading": "{{number}}페이지 불러오는 중…",
    "preview.pageAria": "PDF {{total}}페이지 중 {{number}}페이지",
    "preview.pdfFailed": "PDF 페이지를 읽지 못했습니다. 다시 시도하세요.",
    "preview.pageCounter": "{{number}} / {{total}}",
    "preview.readOnlyPdf": "읽기 전용 PDF 미리 보기",
    "preview.readOnlyFile": "읽기 전용 파일 미리 보기",
    "preview.openHint": "공통 미리 보기를 열거나 원본을 다운로드하세요.",
    "preview.open": "미리 보기 열기",
    "preview.bytesFailed": "원본 바이트 읽기 실패",
    "preview.noBytes": "미리 보기에서 원본 바이트를 반환하지 않았습니다",
    "preview.sheetIncomplete": "워크시트 미리 보기 결과가 불완전합니다",
    "preview.responseIncomplete": "미리 보기 서비스 응답이 불완전합니다",
    "preview.rangeLimit": "{{range}}(앞 {{rows}}행까지)",
    "preview.downloadNoBytes": "다운로드에서 파일 바이트를 반환하지 않았습니다",
    "preview.invalidFileId": "파일 참조가 잘못되었습니다",
    "preview.invalidFileName": "파일 이름이 잘못되었습니다",
    "fileInput.heading": "{{title}} · {{method}}",
    "fileInput.defaultLoading": "기본 메서드를 읽는 중",
    "fileInput.governanceHint": "여기에서 전문 처리를 실행합니다. 메서드 활성화와 일상 기본값은 거버넌스 개요에서 설정합니다.",
    "fileInput.revisions": "로드 {{version}} · 설정 {{revision}}",
    "fileInput.unread": "읽지 않음",
    "fileInput.configLoading": "설정을 읽는 중",
    "fileInput.configUnavailable": "설정 서비스가 연결되지 않았습니다",
    "fileInput.notReady": "플러그인이 준비되지 않았습니다",
    "fileInput.tenantDisabled": "이 테넌트에서 비활성화됨",
    "fileInput.methodDisabled": "현재 메서드가 비활성화됨",
    "fileInput.action": "처리 작업",
    "fileInput.pick": "파일 선택",
    "fileInput.noFile": "선택한 파일 없음",
    "fileInput.fileAria": "처리할 파일",
    "fileInput.remove": "파일 제거",
    "fileInput.preview": "파일 미리보기",
    "fileInput.advanced": "서버 경로 및 고급 처리",
    "fileInput.authorizedPath": "허가된 파일 경로",
    "fileInput.path": "파일 경로",
    "fileInput.pathPlaceholder": "현재 계정에 접근 권한이 있는 파일만",
    "fileInput.content": "쓸 내용",
    "fileInput.format": "대상 형식",
    "fileInput.permissionHint": "경로와 쓰기 권한은 서버에서 확인합니다. 쓰기 및 변환은 처리 시작을 누른 후에만 실행됩니다.",
    "fileInput.nativeOnly": "이 작업은 기본 메서드를 사용합니다. 기본 메서드로 전환하세요.",
    "fileInput.limits": "{{formats}} · 최대 {{maxMB}} MB. 파일이 개인 공간에 자동으로 추가되지 않습니다.",
    "fileInput.running": "처리 중…",
    "fileInput.run": "처리 시작",
    "fileInput.cancel": "대기 중지",
    "fileInput.refresh": "상태 새로고침",
    "fileInput.pathRequired": "이 작업에는 서버 경로가 필요합니다. 파일을 제거하거나 작업을 변경하세요.",
    "fileInput.savedHint": "저장된 설정을 사용하며 이번 선택은 기본값을 변경하지 않습니다.",
    "fileInput.results": "처리 결과",
    "fileInput.resultSummary": "{{filename}} · {{engine}} · {{elapsed}} ms · {{time}}",
    "fileInput.noEngine": "서버가 메서드 영수증을 제공하지 않았습니다",
    "fileInput.noText": "반환된 텍스트가 없습니다. 전체 구조를 펼쳐 확인하세요.",
    "fileInput.download": "전체 결과 다운로드",
    "fileInput.structure": "버전 및 전체 구조",
    "fileInput.emptyResults": "파일을 선택하고 실행하면 현재 메서드의 실제 결과가 표시됩니다.",
    "fileInput.otherResults": "다른 메서드 결과 · {{method}}",
    "fileInput.loadFailed": "읽기 실패",
    "fileInput.readFailed": "파일을 읽을 수 없습니다",
    "fileInput.runFailed": "처리 실패",
    "fileInput.cancelled": "대기를 중지했습니다. 늦게 도착한 결과는 표시하지 않습니다.",
    "fileInput.unsupported": "지원하지 않는 파일 형식",
    "fileInput.tooLarge": "파일이 {{maxMB}} MB를 초과합니다",
    "receipt.none": "이번 턴의 모델 사용 기록이 남아 있지 않습니다.",
    "receipt.unresolved": "해석된 모델이 기록되지 않음",
    "receipt.providerMissing": "공급자가 보고하지 않음",
    "receipt.unknown": "기록되지 않음",
    "receipt.requested": " (요청: {{model}})",
    "receipt.modelLabel": "사용 모델:",
    "receipt.providerLabel": "실제 공급자:",
    "receipt.sourceLabel": "설정 출처:",
    "receipt.confirmationLabel": "결과 확인:",
    "receipt.confirmed": "이번 턴의 실제 호출 확인됨",
    "receipt.unconfirmed": "확인할 수 없음",
    "receipt.revision": "리비전 {{revision}}",
    "receipt.elapsed": "소요 시간 {{time}}",
    "receipt.seconds": "{{value}}초",
    "receipt.requestLabel": "이번 턴의 요청:",
    "receipt.effectiveLabel": "공급자가 실제 사용:",
    "receipt.maxTokens": "최대 출력 {{count}} 토큰",
    "receipt.effort": "추론 강도 {{value}}",
    "receipt.temperature": "온도 {{value}}",
    "receipt.extraCount": "추가 매개변수 {{count}}개",
    "receipt.effort.off": "사용 안 함",
    "receipt.effort.low": "낮음",
    "receipt.effort.high": "높음",
    "receipt.effort.max": "최대",
    "receipt.source.product": "제품 사전 설정",
    "receipt.source.tenant": "조직 설정",
    "receipt.source.platformDefaults": "플랫폼 기본 설정",
    "receipt.source.explicit": "이번 호출에서 지정",
    "receipt.source.saved": "저장된 설정",
    "receipt.source.default": "기본 프로필",
    "modelMode.native.label": "DSH 네이티브 대화",
    "modelMode.native.description": "공식 Agent가 허가된 도구와 지속적인 대화를 실행합니다",
    "modelMode.native.unavailable": "네이티브 실행을 일시적으로 사용할 수 없습니다. 나중에 다시 시도하세요",
    "modelMode.account.unavailable": "현재 계정을 사용할 수 없습니다. 다시 로그인하세요",
    "modelMode.native.dependencies": "네이티브 실행 의존 기능이 아직 준비되지 않았습니다",
    "modelMode.dependencies": "실행 의존 기능이 아직 준비되지 않았습니다",
    "modelCapacity.unreadable": "모델 채널 실행 상태를 현재 읽을 수 없습니다. 설정은 저장되었지만 모델 용량 적용 여부는 확인되지 않았습니다.",
    "modelCosts.coverage": "기록에는 비용 관리 활성화 시점에 보존되어 있던 항목만 포함됩니다. 수신하지 못한 공급자 사용량은 확인된 금액에 포함되지 않습니다."
  }
};
var UI_TRANSLATIONS = Object.freeze({ "zh-Hans": UI_BASE_MESSAGES, ...Object.fromEntries(Object.entries(rows).map(([locale, messages]) => [locale, Object.freeze(messages)])) });

// packages/dsh-ui/pagination.mjs
var PAGINATION_MESSAGES = Object.freeze({
  "pagination.navTop": "结果顶部翻页",
  "pagination.navBottom": "结果底部翻页",
  "pagination.summaryTop": "第 {{page}} / {{pages}} 页 · 共 {{total}} 条",
  "pagination.summaryBottom": "共 {{total}} 条 · 第 {{page}} / {{pages}} 页",
  "pagination.previous": "上一页",
  "pagination.next": "下一页",
  "pagination.page": "第 {{page}} 页",
  "pagination.labelTop": "{{label}}（顶部）",
  "pagination.jumpLabel": "跳转页码",
  "pagination.jump": "前往{{input}}页",
  "pagination.go": "跳转",
  "pagination.invalid": "请输入 1–{{count}} 之间的整数页码"
});

// packages/dsh-ui/notice.mjs
var NOTICE_MESSAGES = Object.freeze({ "notice.close": "关闭提示" });

// packages/dsh-ui/localization-dom.mjs
var DOM_CONTROL_TRANSLATIONS = Object.freeze({
  "zh-Hant": {
    "pagination.navTop": "結果頂部分頁",
    "pagination.navBottom": "結果底部分頁",
    "pagination.summaryTop": "第 {{page}} / {{pages}} 頁 · 共 {{total}} 筆",
    "pagination.summaryBottom": "共 {{total}} 筆 · 第 {{page}} / {{pages}} 頁",
    "pagination.previous": "上一頁",
    "pagination.next": "下一頁",
    "pagination.page": "第 {{page}} 頁",
    "pagination.labelTop": "{{label}}（頂部）",
    "pagination.jumpLabel": "跳轉頁碼",
    "pagination.jump": "前往{{input}}頁",
    "pagination.go": "跳轉",
    "pagination.invalid": "請輸入 1–{{count}} 之間的整數頁碼",
    "notice.close": "關閉提示"
  },
  en: {
    "pagination.navTop": "Result pagination (top)",
    "pagination.navBottom": "Result pagination (bottom)",
    "pagination.summaryTop": "Page {{page}} of {{pages}} · Total: {{total}}",
    "pagination.summaryBottom": "Total: {{total}} · Page {{page}} of {{pages}}",
    "pagination.previous": "Previous page",
    "pagination.next": "Next page",
    "pagination.page": "Page {{page}}",
    "pagination.labelTop": "{{label}} (top)",
    "pagination.jumpLabel": "Page number to go to",
    "pagination.jump": "Go to page {{input}}",
    "pagination.go": "Go",
    "pagination.invalid": "Enter a whole page number from 1 to {{count}}",
    "notice.close": "Dismiss notification"
  },
  es: {
    "pagination.navTop": "Paginación de resultados (arriba)",
    "pagination.navBottom": "Paginación de resultados (abajo)",
    "pagination.summaryTop": "Página {{page}} de {{pages}} · Total: {{total}}",
    "pagination.summaryBottom": "Total: {{total}} · Página {{page}} de {{pages}}",
    "pagination.previous": "Página anterior",
    "pagination.next": "Página siguiente",
    "pagination.page": "Página {{page}}",
    "pagination.labelTop": "{{label}} (arriba)",
    "pagination.jumpLabel": "Número de página de destino",
    "pagination.jump": "Ir a la página {{input}}",
    "pagination.go": "Ir",
    "pagination.invalid": "Introduce un número entero de página entre 1 y {{count}}",
    "notice.close": "Cerrar aviso"
  },
  fr: {
    "pagination.navTop": "Pagination des résultats (en haut)",
    "pagination.navBottom": "Pagination des résultats (en bas)",
    "pagination.summaryTop": "Page {{page}} sur {{pages}} · Total : {{total}}",
    "pagination.summaryBottom": "Total : {{total}} · Page {{page}} sur {{pages}}",
    "pagination.previous": "Page précédente",
    "pagination.next": "Page suivante",
    "pagination.page": "Page {{page}}",
    "pagination.labelTop": "{{label}} (en haut)",
    "pagination.jumpLabel": "Numéro de la page souhaitée",
    "pagination.jump": "Aller à la page {{input}}",
    "pagination.go": "Aller",
    "pagination.invalid": "Saisissez un numéro de page entier entre 1 et {{count}}",
    "notice.close": "Fermer la notification"
  },
  de: {
    "pagination.navTop": "Ergebnisseiten (oben)",
    "pagination.navBottom": "Ergebnisseiten (unten)",
    "pagination.summaryTop": "Seite {{page}} von {{pages}} · Gesamt: {{total}}",
    "pagination.summaryBottom": "Gesamt: {{total}} · Seite {{page}} von {{pages}}",
    "pagination.previous": "Vorherige Seite",
    "pagination.next": "Nächste Seite",
    "pagination.page": "Seite {{page}}",
    "pagination.labelTop": "{{label}} (oben)",
    "pagination.jumpLabel": "Gewünschte Seitennummer",
    "pagination.jump": "Zu Seite {{input}}",
    "pagination.go": "Öffnen",
    "pagination.invalid": "Geben Sie eine ganze Seitennummer zwischen 1 und {{count}} ein",
    "notice.close": "Hinweis schließen"
  },
  "pt-BR": {
    "pagination.navTop": "Paginação dos resultados (acima)",
    "pagination.navBottom": "Paginação dos resultados (abaixo)",
    "pagination.summaryTop": "Página {{page}} de {{pages}} · Total: {{total}}",
    "pagination.summaryBottom": "Total: {{total}} · Página {{page}} de {{pages}}",
    "pagination.previous": "Página anterior",
    "pagination.next": "Próxima página",
    "pagination.page": "Página {{page}}",
    "pagination.labelTop": "{{label}} (acima)",
    "pagination.jumpLabel": "Número da página desejada",
    "pagination.jump": "Ir para a página {{input}}",
    "pagination.go": "Ir",
    "pagination.invalid": "Digite um número inteiro de página entre 1 e {{count}}",
    "notice.close": "Fechar aviso"
  },
  ja: {
    "pagination.navTop": "検索結果のページ切り替え（上部）",
    "pagination.navBottom": "検索結果のページ切り替え（下部）",
    "pagination.summaryTop": "{{pages}}ページ中{{page}}ページ · 全{{total}}件",
    "pagination.summaryBottom": "全{{total}}件 · {{pages}}ページ中{{page}}ページ",
    "pagination.previous": "前のページ",
    "pagination.next": "次のページ",
    "pagination.page": "{{page}}ページ",
    "pagination.labelTop": "{{label}}（上部）",
    "pagination.jumpLabel": "移動先のページ番号",
    "pagination.jump": "{{input}}ページへ",
    "pagination.go": "移動",
    "pagination.invalid": "1～{{count}}の整数でページ番号を入力してください",
    "notice.close": "通知を閉じる"
  },
  ru: {
    "pagination.navTop": "Переход по страницам результатов (сверху)",
    "pagination.navBottom": "Переход по страницам результатов (снизу)",
    "pagination.summaryTop": "Страница {{page}} из {{pages}} · Всего: {{total}}",
    "pagination.summaryBottom": "Всего: {{total}} · Страница {{page}} из {{pages}}",
    "pagination.previous": "Предыдущая страница",
    "pagination.next": "Следующая страница",
    "pagination.page": "Страница {{page}}",
    "pagination.labelTop": "{{label}} (сверху)",
    "pagination.jumpLabel": "Номер нужной страницы",
    "pagination.jump": "Перейти на страницу {{input}}",
    "pagination.go": "Перейти",
    "pagination.invalid": "Введите целый номер страницы от 1 до {{count}}",
    "notice.close": "Закрыть уведомление"
  },
  ar: {
    "pagination.navTop": "التنقل بين صفحات النتائج (أعلى)",
    "pagination.navBottom": "التنقل بين صفحات النتائج (أسفل)",
    "pagination.summaryTop": "الصفحة {{page}} من {{pages}} · الإجمالي: {{total}}",
    "pagination.summaryBottom": "الإجمالي: {{total}} · الصفحة {{page}} من {{pages}}",
    "pagination.previous": "الصفحة السابقة",
    "pagination.next": "الصفحة التالية",
    "pagination.page": "الصفحة {{page}}",
    "pagination.labelTop": "{{label}} (أعلى)",
    "pagination.jumpLabel": "رقم الصفحة المطلوبة",
    "pagination.jump": "انتقل إلى الصفحة {{input}}",
    "pagination.go": "انتقال",
    "pagination.invalid": "أدخل رقم صفحة صحيحًا من 1 إلى {{count}}",
    "notice.close": "إغلاق التنبيه"
  },
  ko: {
    "pagination.navTop": "검색 결과 페이지 이동 (위쪽)",
    "pagination.navBottom": "검색 결과 페이지 이동 (아래쪽)",
    "pagination.summaryTop": "{{pages}}페이지 중 {{page}}페이지 · 총 {{total}}건",
    "pagination.summaryBottom": "총 {{total}}건 · {{pages}}페이지 중 {{page}}페이지",
    "pagination.previous": "이전 페이지",
    "pagination.next": "다음 페이지",
    "pagination.page": "{{page}}페이지",
    "pagination.labelTop": "{{label}} (위쪽)",
    "pagination.jumpLabel": "이동할 페이지 번호",
    "pagination.jump": "{{input}}페이지로",
    "pagination.go": "이동",
    "pagination.invalid": "1~{{count}} 사이의 정수 페이지 번호를 입력하세요",
    "notice.close": "알림 닫기"
  }
});

// apps/web/src/localization/common.mjs
var rows2 = {
  "zh-Hans": [
    "语言",
    "显示语言",
    "跟随系统",
    "用于界面和默认回复；可在对话中另行指定输出语言。",
    "多语言暂未启用，当前使用简体中文。",
    "正在保存…",
    "语言偏好已保存。",
    "保存失败，原生效语言保持；所选草稿已保留。",
    "选择已在其他客户端更新，请核对后重试。",
    "重试保存",
    "原偏好暂不可用，已按系统规则回退；偏好仍保留。",
    "多语言暂不可用，当前使用简体中文；已有偏好仍保留。"
  ],
  "zh-Hant": [
    "語言",
    "顯示語言",
    "跟隨系統",
    "用於介面和預設回覆；可在對話中另行指定輸出語言。",
    "多語言暫未啟用，目前使用簡體中文。",
    "正在儲存…",
    "語言偏好已儲存。",
    "儲存失敗，原生效語言維持；所選草稿已保留。",
    "選擇已在其他用戶端更新，請核對後重試。",
    "重試儲存",
    "原偏好暫不可用，已依系統規則切換；偏好仍保留。",
    "多語言暫時無法使用，目前使用簡體中文；既有偏好仍保留。"
  ],
  "en": [
    "Language",
    "Display language",
    "Follow system",
    "Applies to the interface and default replies. You can request another output language in chat.",
    "Multilingual support is currently off. Simplified Chinese is in use.",
    "Saving…",
    "Language preference saved.",
    "Save failed. The active language is unchanged; your selection is retained.",
    "The choice changed in another client. Review it and try again.",
    "Retry save",
    "Your preference is currently unavailable. The system fallback is in use; your preference is retained.",
    "Multilingual support is temporarily unavailable. Simplified Chinese is in use; your preference is retained."
  ],
  "es": [
    "Idioma",
    "Idioma de la interfaz",
    "Seguir el sistema",
    "Se aplica a la interfaz y a las respuestas predeterminadas. Puedes pedir otro idioma en el chat.",
    "El soporte multilingüe está desactivado. Se usa chino simplificado.",
    "Guardando…",
    "Preferencia de idioma guardada.",
    "No se pudo guardar. El idioma activo no cambia; se conserva tu selección.",
    "La selección cambió en otro cliente. Revísala e inténtalo de nuevo.",
    "Reintentar guardar",
    "Tu preferencia no está disponible. Se aplica la alternativa del sistema; se conserva tu preferencia.",
    "El soporte multilingüe no está disponible temporalmente. Se usa chino simplificado y se conserva tu preferencia."
  ],
  "fr": [
    "Langue",
    "Langue d’affichage",
    "Suivre le système",
    "S’applique à l’interface et aux réponses par défaut. Vous pouvez demander une autre langue dans la conversation.",
    "Le mode multilingue est désactivé. Le chinois simplifié est utilisé.",
    "Enregistrement…",
    "Préférence de langue enregistrée.",
    "Échec de l’enregistrement. La langue active reste inchangée ; votre sélection est conservée.",
    "Le choix a changé sur un autre client. Vérifiez-le et réessayez.",
    "Réessayer l’enregistrement",
    "Votre préférence est indisponible. La langue de repli du système est utilisée ; votre préférence est conservée.",
    "Le mode multilingue est temporairement indisponible. Le chinois simplifié est utilisé ; votre préférence est conservée."
  ],
  "de": [
    "Sprache",
    "Anzeigesprache",
    "Systemeinstellung verwenden",
    "Gilt für die Oberfläche und Standardantworten. Im Chat können Sie eine andere Ausgabesprache anfordern.",
    "Die mehrsprachige Unterstützung ist deaktiviert. Vereinfachtes Chinesisch wird verwendet.",
    "Wird gespeichert…",
    "Spracheinstellung gespeichert.",
    "Speichern fehlgeschlagen. Die aktive Sprache bleibt unverändert; Ihre Auswahl bleibt erhalten.",
    "Die Auswahl wurde in einem anderen Client geändert. Bitte prüfen und erneut versuchen.",
    "Speichern erneut versuchen",
    "Ihre Einstellung ist derzeit nicht verfügbar. Die Systemsprache wird verwendet; Ihre Einstellung bleibt erhalten.",
    "Die Mehrsprachenfunktion ist vorübergehend nicht verfügbar. Vereinfachtes Chinesisch wird verwendet; Ihre Einstellung bleibt gespeichert."
  ],
  "pt-BR": [
    "Idioma",
    "Idioma da interface",
    "Seguir o sistema",
    "Aplica-se à interface e às respostas padrão. Você pode pedir outro idioma na conversa.",
    "O suporte a vários idiomas está desativado. O chinês simplificado está em uso.",
    "Salvando…",
    "Preferência de idioma salva.",
    "Falha ao salvar. O idioma ativo não mudou; sua seleção foi mantida.",
    "A escolha mudou em outro cliente. Confira e tente novamente.",
    "Tentar salvar novamente",
    "Sua preferência está indisponível. O idioma alternativo do sistema está em uso; sua preferência foi mantida.",
    "O suporte a vários idiomas está temporariamente indisponível. O chinês simplificado está em uso; sua preferência foi mantida."
  ],
  "ja": [
    "言語",
    "表示言語",
    "システムに従う",
    "画面と既定の返信に適用します。会話では別の出力言語を指定できます。",
    "多言語機能は現在無効です。簡体字中国語を使用しています。",
    "保存中…",
    "言語設定を保存しました。",
    "保存できませんでした。有効な言語は変更せず、選択内容を保持しています。",
    "別のクライアントで設定が変更されました。確認して再試行してください。",
    "保存を再試行",
    "選択した言語は現在利用できないため、システムの代替言語を使用しています。設定は保持しています。",
    "多言語機能を一時的に利用できません。簡体字中国語で表示し、言語設定は保持しています。"
  ],
  "ru": [
    "Язык",
    "Язык интерфейса",
    "Как в системе",
    "Применяется к интерфейсу и ответам по умолчанию. В чате можно запросить другой язык ответа.",
    "Многоязычная поддержка отключена. Используется упрощённый китайский.",
    "Сохранение…",
    "Языковая настройка сохранена.",
    "Не удалось сохранить. Активный язык не изменён; ваш выбор сохранён в форме.",
    "Выбор изменён в другом клиенте. Проверьте его и повторите попытку.",
    "Повторить сохранение",
    "Выбранный язык недоступен. Используется резервный язык системы; ваша настройка сохранена.",
    "Многоязычный режим временно недоступен. Используется упрощённый китайский; ваш выбор сохранён."
  ],
  "ar": [
    "اللغة",
    "لغة العرض",
    "اتباع النظام",
    "تُطبّق على الواجهة والردود الافتراضية. يمكنك طلب لغة إخراج أخرى في المحادثة.",
    "دعم اللغات المتعددة معطّل حالياً. تُستخدم الصينية المبسطة.",
    "جارٍ الحفظ…",
    "تم حفظ تفضيل اللغة.",
    "تعذّر الحفظ. لم تتغير اللغة الفعّالة، وتم الاحتفاظ باختيارك في النموذج.",
    "تغيّر الاختيار في عميل آخر. راجعه ثم أعد المحاولة.",
    "إعادة محاولة الحفظ",
    "تفضيلك غير متاح حالياً. تُستخدم لغة النظام البديلة، مع الاحتفاظ بتفضيلك.",
    "الدعم متعدد اللغات غير متاح مؤقتاً. تُستخدم الصينية المبسطة مع الاحتفاظ بتفضيلك."
  ],
  "ko": [
    "언어",
    "표시 언어",
    "시스템 설정 따르기",
    "화면과 기본 답변에 적용됩니다. 대화에서 다른 출력 언어를 요청할 수 있습니다.",
    "다국어 기능이 꺼져 있어 현재 중국어 간체를 사용합니다.",
    "저장 중…",
    "언어 설정을 저장했습니다.",
    "저장하지 못했습니다. 적용 중인 언어는 그대로이며 선택한 내용은 유지됩니다.",
    "다른 클라이언트에서 설정이 변경되었습니다. 확인한 뒤 다시 시도하세요.",
    "저장 다시 시도",
    "선택한 언어를 현재 사용할 수 없어 시스템 대체 언어를 사용합니다. 설정은 유지됩니다.",
    "다국어 기능을 일시적으로 사용할 수 없습니다. 중국어 간체를 사용하며 언어 설정은 유지됩니다."
  ]
};
var keys2 = ["title", "display", "follow", "hint", "off", "saving", "saved", "failed", "conflict", "retry", "unavailable", "degraded"];
var COMMON_BASE = Object.freeze(Object.fromEntries(keys2.map((key, index) => ["language." + key, rows2["zh-Hans"][index]])));
var LANGUAGE_NAMES = Object.freeze({ "zh-Hans": "简体中文", "zh-Hant": "繁體中文", "en": "English", "es": "Español", "fr": "Français", "de": "Deutsch", "pt-BR": "Português (Brasil)", "ja": "日本語", "ru": "Русский", "ar": "العربية", "ko": "한국어" });
function registerCommon(client) {
  const namespace = "platform.common", generation = "builtin-v8";
  client.setNamespaceGeneration(namespace, generation);
  for (const [locale, values] of Object.entries(rows2)) {
    client.registerBundle(namespace, generation, { schema_version: 1, namespace, locale, resource_version: generation, messages: { ...Object.fromEntries(keys2.map((key, index) => ["language." + key, values[index]])), ...UI_TRANSLATIONS[locale], ...locale === "zh-Hans" ? { ...PAGINATION_MESSAGES, ...NOTICE_MESSAGES } : DOM_CONTROL_TRANSLATIONS[locale] } });
  }
}

// apps/web/src/localization/preferences.mjs
var nextId = 0;
function mountLocalePreferences(container, api) {
  if (!(container instanceof HTMLElement) || container.childNodes.length) throw Error("locale_container_required");
  const root = document.createElement("section"), heading = document.createElement("h3"), row = document.createElement("label"), label = document.createElement("span"), select = document.createElement("select"), hint = document.createElement("p"), notice = document.createElement("p"), retry = document.createElement("button");
  root.className = "dsh-locale-preferences";
  root.style.cssText = "display:grid;gap:8px;min-inline-size:0";
  heading.style.cssText = "margin:8px 0;font-size:14px";
  row.style.cssText = "display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:12px";
  select.dataset.localeSelect = "";
  select.id = "dsh-locale-" + ++nextId;
  row.htmlFor = select.id;
  select.style.cssText = "max-inline-size:100%;min-inline-size:10rem;font:inherit;color:inherit;background:var(--card,#fff);border:1px solid var(--border,#cbd5e1);border-radius:6px;padding:7px 10px";
  hint.style.cssText = notice.style.cssText = "margin:0;color:var(--ink-2,#64748b);font-size:12px;line-height:1.6;overflow-wrap:anywhere";
  notice.setAttribute("role", "status");
  notice.setAttribute("aria-live", "polite");
  retry.type = "button";
  retry.className = "btn";
  retry.dataset.localeRetry = "";
  row.append(label, select);
  root.append(heading, row, hint, notice, retry);
  container.append(root);
  let dead = false, busy = false, draft, feedback = "";
  const t2 = (key) => api.t("platform.common", "language." + key);
  function paint() {
    if (dead) return;
    const state = api.getLocale(), selected = draft !== void 0 ? draft : state.preference_locale || "";
    heading.textContent = t2("title");
    label.textContent = t2("display");
    hint.textContent = t2("hint");
    const choices = [["", t2("follow")], ...state.available_locales.map((code) => [code, LANGUAGE_NAMES[code]])];
    if (selected && !state.available_locales.includes(selected)) choices.push([selected, LANGUAGE_NAMES[selected]]);
    const signature = JSON.stringify(choices);
    if (select.dataset.choices !== signature) {
      select.replaceChildren(...choices.map(([value, text]) => {
        const option = document.createElement("option");
        option.value = value;
        option.textContent = text;
        option.disabled = Boolean(value) && !state.available_locales.includes(value);
        return option;
      }));
      select.dataset.choices = signature;
    }
    const active = state.status === "active";
    row.hidden = heading.hidden = hint.hidden = !active;
    row.style.display = active ? "flex" : "none";
    select.value = selected;
    select.disabled = busy || !active;
    const reason = !active ? state.status === "degraded" ? "degraded" : "off" : busy ? "saving" : feedback || (state.preference_locale && !state.available_locales.includes(state.preference_locale) ? "unavailable" : "");
    notice.textContent = reason ? t2(reason) : "";
    retry.textContent = t2("retry");
    retry.hidden = !["failed", "conflict"].includes(feedback) || busy || state.status !== "active";
  }
  async function save() {
    if (dead || busy || draft === void 0) return;
    busy = true;
    feedback = "";
    paint();
    try {
      await api.setPreference(draft || null);
      if (dead) return;
      draft = void 0;
      feedback = "saved";
    } catch (error2) {
      if (dead) return;
      feedback = error2?.status === 409 ? "conflict" : "failed";
    } finally {
      busy = false;
      if (!dead) paint();
    }
  }
  select.onchange = () => {
    draft = select.value;
    void save();
  };
  retry.onclick = () => void save();
  const unsubscribe = api.subscribeLocale(paint);
  paint();
  void api.refresh().catch(() => {
    if (!dead) {
      feedback = "failed";
      paint();
    }
  });
  return Object.freeze({ destroy() {
    if (dead) return;
    dead = true;
    unsubscribe();
    select.onchange = null;
    retry.onclick = null;
    root.remove();
  } });
}

// apps/web/src/localization/host.mjs
var LOCALIZATION_CHANGED = "dsh:localization-changed";
function createLocalizationHost({ readSession, fetch: fetcher, eventTarget, document: document2 }) {
  const client = createLocalizationClient({ readIdentity: () => readSession().identity, request: async (path, options) => {
    if (!["/localization/context", "/me/locale"].includes(path)) throw Error("invalid_locale_endpoint");
    const session = readSession();
    const response = await fetcher("/api/v1" + path, {
      ...options,
      credentials: "same-origin",
      redirect: "error",
      cache: "no-store",
      headers: { ...options.headers, ...session.token ? { Authorization: "Bearer " + session.token } : {} }
    });
    if (!response.ok) throw Object.assign(Error("locale_request_failed"), { status: response.status });
    return response.json();
  } });
  registerCommon(client);
  const resources = createLocaleResourceLoader({ client, fetch: fetcher, readIdentity: () => readSession().identity, eventTarget, document: document2 });
  const refresh = () => {
    void client.refresh().catch(() => {
    });
  };
  let stops = null;
  return Object.freeze({
    client,
    getNamespaceGeneration: (namespace) => resources.getNamespaceGeneration(namespace),
    acquireResources: (options) => resources.acquire(options),
    getNamespaceInstance: (namespace) => resources.getNamespaceInstance(namespace),
    captureResourceInstances: () => resources.captureResourceInstances(),
    start() {
      if (stops) throw Error("locale_host_already_started");
      const stopResources = resources.start();
      const apply = () => {
        document2.documentElement.setAttribute("lang", client.getLocale().effective_locale);
        document2.documentElement.setAttribute("dir", client.getDirection());
      };
      const visible = () => {
        if (document2.visibilityState === "visible") refresh();
      };
      const storage = (event) => {
        if (event.key === null || ["dsh_token", "dsh_account"].includes(event.key)) refresh();
      };
      const unsubscribe = client.subscribeLocale(apply);
      apply();
      eventTarget.addEventListener("focus", refresh);
      eventTarget.addEventListener(LOCALIZATION_CHANGED, refresh);
      eventTarget.addEventListener("dsh:plugin-state-changed", refresh);
      eventTarget.addEventListener("storage", storage);
      document2.addEventListener("visibilitychange", visible);
      let closed = false;
      const stop = () => {
        if (closed) return;
        closed = true;
        unsubscribe();
        stopResources();
        eventTarget.removeEventListener("focus", refresh);
        eventTarget.removeEventListener(LOCALIZATION_CHANGED, refresh);
        eventTarget.removeEventListener("dsh:plugin-state-changed", refresh);
        eventTarget.removeEventListener("storage", storage);
        document2.removeEventListener("visibilitychange", visible);
        stops = null;
      };
      stops = stop;
      return stop;
    },
    capability(ensureCurrent, signal) {
      const subscriptions = /* @__PURE__ */ new Set(), mounts = /* @__PURE__ */ new Set();
      const check = () => {
        ensureCurrent();
        if (signal.aborted) throw new DOMException("Locale UI has unmounted", "AbortError");
      };
      signal.addEventListener("abort", () => {
        for (const handle of mounts) handle.destroy();
        mounts.clear();
        for (const close of subscriptions) close();
        subscriptions.clear();
      }, { once: true });
      const sync = (name) => (...args) => {
        check();
        return client[name](...args);
      };
      const asyncCall = (name) => async (...args) => {
        check();
        const result = await client[name](...args);
        check();
        return result;
      };
      const facade = Object.freeze({
        version: 1,
        getLocale: sync("getLocale"),
        getDirection: sync("getDirection"),
        t: sync("t"),
        formatNumber: sync("formatNumber"),
        formatDate: sync("formatDate"),
        refresh: asyncCall("refresh"),
        readPreference: asyncCall("readPreference"),
        setPreference: (locale) => asyncCall("setPreference")(locale, check),
        mountPreferences(container) {
          check();
          const mounted = mountLocalePreferences(container, facade);
          let closed = false;
          const handle = Object.freeze({ destroy() {
            if (closed) return;
            closed = true;
            mounted.destroy();
            mounts.delete(handle);
          } });
          mounts.add(handle);
          return handle;
        },
        subscribeLocale(listener) {
          check();
          const unsubscribe = client.subscribeLocale(() => {
            try {
              check();
            } catch {
              return;
            }
            listener();
          });
          let closed = false;
          const close = () => {
            if (closed) return;
            closed = true;
            unsubscribe();
            subscriptions.delete(close);
          };
          subscriptions.add(close);
          return close;
        }
      });
      return facade;
    }
  });
}

// apps/web/src/localization/development-source-presentation.mjs
import { parseMessageDescriptor } from "../_api-client.js";
var fields = /* @__PURE__ */ new Set(["name", "summary", "details.provider", "details.input", "details.output", "details.permissions", "details.example", "details.failure", "details.limit"]);
var locales = /* @__PURE__ */ new Set(["zh-Hans", "zh-Hant", "en", "es", "fr", "de", "pt-BR", "ja", "ru", "ar", "ko"]);
var data = (v, k) => {
  try {
    if (!v || typeof v !== "object") return void 0;
    const d = Object.getOwnPropertyDescriptor(v, k);
    return d && Object.hasOwn(d, "value") ? d.value : void 0;
  } catch {
    return void 0;
  }
};
var plain3 = (v) => v !== null && typeof v === "object" && [Object.prototype, null].includes(Object.getPrototypeOf(v));
function safe(value, budget = { n: 0 }, depth = 0) {
  if (++budget.n > 5e4 || depth > 24) return false;
  if (value === null || typeof value === "string" || typeof value === "boolean" || typeof value === "number" && Number.isFinite(value)) return true;
  if ((Array.isArray(value) ? Object.getPrototypeOf(value) !== Array.prototype : !plain3(value)) || Object.getOwnPropertySymbols(value).length) return false;
  for (const d of Object.values(Object.getOwnPropertyDescriptors(value))) {
    if (!Object.hasOwn(d, "value") || !safe(d.value, budget, depth + 1)) return false;
  }
  return true;
}
var noteIndex = (field) => {
  const match = /^details\.consumers\.(0|[1-9][0-9]?)\.note$/.exec(field);
  return match && Number(match[1]) < 64 ? Number(match[1]) : null;
};
var stepIndex = (field) => field === "details.steps.0" ? 0 : field === "details.steps.1" ? 1 : null;
var raw = (dto, field) => {
  const details = data(dto, "details"), step = stepIndex(field), index = noteIndex(field);
  let value;
  if (step !== null) {
    const rows3 = data(details, "steps");
    value = Array.isArray(rows3) ? data(rows3, String(step)) : void 0;
  } else if (index !== null) {
    const rows3 = data(details, "consumers");
    value = Array.isArray(rows3) ? data(data(rows3, String(index)), "note") : void 0;
  } else value = field.startsWith("details.") ? data(details, field.slice(8)) : data(dto, field);
  return typeof value === "string" ? value : "";
};
var id = (v) => typeof v === "string" && v.length <= 256 && /^[a-z0-9][a-z0-9:._-]*$/.test(v);
function source(v) {
  if (!plain3(v)) return null;
  const reference2 = data(v, "reference"), revision = data(v, "revision"), sha2562 = data(v, "sha256");
  if (typeof reference2 !== "string" || reference2.length > 512 || reference2.startsWith("/") || reference2.includes("\\") || reference2.split("/").some((p) => !p || p === "." || p === "..") || reference2.includes("\0") || typeof revision !== "string" || revision.length > 256 || typeof sha2562 !== "string" || !/^[a-f0-9]{64}$/.test(sha2562)) return null;
  return Object.freeze({ reference: reference2, revision, sha256: sha2562 });
}
var same = (a, b) => a && b && a.reference === b.reference && a.revision === b.revision && a.sha256 === b.sha256;
var plaintext = (v) => typeof v === "string" && v.length <= 1048576 && !/\u0000|[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/u.test(v);
var CATALOG = "plugins/_runtime/src/dsh_plugin_runtime/development_catalog.py";
var SDK = "plugins/_runtime/src/dsh_plugin_runtime/public_services.py";
var UI_DIR = "packages/dsh-ui/source-presentation-compound";
var NOTE_DIR = "plugins/_runtime/src/dsh_plugin_runtime/source_presentation_compound";
var NOTE = "{{consumerName}} · hosting.public_interfaces.consumes源码声明；运行未核验";
var uiIds = /* @__PURE__ */ new Set(["ui:pagination", "ui:notice", "ui:file-preview", "ui:theme", "ui:file-input-runner", "ui:build-plugin", "ui:react", "ui:assets", "ui:professional", "ui:model-routing-receipt", "ui:localization", "ui:localization-dom", "ui:messages"]);
var aliases = { "service:plugin-settings": "platform.plugin.settings.v1", "service:files-access": "platform.files.access.v1", "sdk:office-reader": "runtime.office.inspect.v1" };
var exact = (value, keys3) => plain3(value) && Object.keys(value).length === keys3.length && keys3.every((k) => Object.hasOwn(value, k));
var reference = (v) => typeof v === "string" && v.length > 0 && v.length <= 512 && !v.startsWith("/") && !v.includes("\\") && !v.includes("\0") && v.split("/").every((p) => p && p !== "." && p !== "..");
var strictSource = (v) => exact(v, ["reference", "revision", "sha256"]) ? source(v) : null;
var slots = (s) => [...s.matchAll(/{{\s*([A-Za-z][A-Za-z0-9_]*)\s*}}/g)].map((m) => m[1]);
var format = (s, p) => s.replace(/{{\s*([A-Za-z][A-Za-z0-9_]*)\s*}}/g, (_, name) => String(p[name]));
function noteContext(dto, field) {
  const index = noteIndex(field), details = data(dto, "details"), rows3 = data(details, "consumers");
  if (index === null || !Array.isArray(rows3) || index >= rows3.length) return null;
  const row = data(rows3, String(index)), file = data(row, "file"), symbol = data(row, "symbol"), interfaceId = data(details, "interface"), rid = data(dto, "id"), origin = data(data(dto, "source"), "reference");
  if (!reference(file) || typeof symbol !== "string" || typeof interfaceId !== "string" || typeof rid !== "string") return null;
  if (origin === SDK) {
    if (rid !== "platform-sdk:" + interfaceId && aliases[rid] !== interfaceId) return null;
  } else {
    const provider = data(details, "providerId");
    if (typeof provider !== "string" || origin !== "plugins/" + provider + "/plugin.json" || rid !== "plugin:" + provider + ":" + interfaceId) return null;
  }
  return { index, file, symbol, interface: interfaceId };
}
var sameContext = (a, b) => a && b && ["index", "file", "symbol", "interface"].every((k) => a[k] === b[k]);
function compoundRows(response, batch, records) {
  const fail = () => {
    throw Error("invalid_compound_presentation");
  };
  if (!exact(response, ["schema_version", "fields", "gaps", "compound_format", "dependencies", "metrics"]) || response.schema_version !== 2 || response.compound_format !== "dependency-table-v1") fail();
  if (!Array.isArray(response.dependencies) || !Array.isArray(response.gaps)) fail();
  const table = response.dependencies, byReference = /* @__PURE__ */ new Map();
  for (let index = 0; index < table.length; index++) {
    const item = table[index];
    if (!exact(item, ["reference", "sha256"]) || !reference(item.reference) || typeof item.sha256 !== "string" || !/^[a-f0-9]{64}$/.test(item.sha256) || byReference.has(item.reference)) fail();
    byReference.set(item.reference, index);
  }
  const metrics = response.metrics;
  if (!exact(metrics, ["files", "bytes", "projection_calls", "fields", "elapsed_ms", "response_bytes"]) || metrics.fields !== response.fields.length || metrics.projection_calls !== 1) fail();
  for (const key of ["files", "bytes", "projection_calls", "fields", "response_bytes"]) if (!Number.isSafeInteger(metrics[key]) || metrics[key] < 0) fail();
  if (typeof metrics.elapsed_ms !== "number" || !Number.isFinite(metrics.elapsed_ms) || metrics.elapsed_ms < 0 || metrics.response_bytes > 1048576) fail();
  for (const gap of response.gaps) {
    if (!plain3(gap) || !Object.hasOwn(gap, "record_id") || !Object.hasOwn(gap, "reason") || Object.keys(gap).some((k) => !["record_id", "field_path", "reason", "locales"].includes(k)) || !batch.includes(gap.record_id) || !plaintext(gap.reason)) fail();
    if (Object.hasOwn(gap, "field_path") && !plaintext(gap.field_path) || Object.hasOwn(gap, "locales") && (!Array.isArray(gap.locales) || gap.locales.some((l) => !locales.has(l)))) fail();
  }
  const used = /* @__PURE__ */ new Set(), result = [];
  for (const row of response.fields) {
    const rid = data(row, "record_id"), field = data(row, "field_path"), dto = records.get(rid), index = typeof field === "string" ? noteIndex(field) : null, step = typeof field === "string" ? stepIndex(field) : null;
    const note = index !== null, kind = note ? "note" : step !== null ? "step" : "scalar";
    if (!dto || !batch.includes(rid) || !exact(row, ["record_id", "field_path", "source", "raw", "declaration", "dependency_refs", "values", ...note ? ["context"] : []]) || typeof field !== "string" || !fields.has(field) && kind === "scalar") fail();
    const proof = strictSource(row.source), original = raw(dto, field), dtoSource = strictSource(data(dto, "source"));
    if (!proof || !same(proof, dtoSource) || typeof row.raw !== "string" || row.raw !== original || !plain3(row.values)) fail();
    const refs = row.dependency_refs;
    if (!Array.isArray(refs) || refs.some((i) => !Number.isSafeInteger(i) || i < 0 || i >= table.length) || new Set(refs).size !== refs.length) fail();
    const references = new Set(refs.map((i) => table[i].reference));
    for (const i of refs) used.add(i);
    if (!references.has(proof.reference) || table[byReference.get(proof.reference)]?.sha256 !== proof.sha256) fail();
    const dec = row.declaration;
    if (!exact(dec, ["reference", "field_path", "descriptor"]) && !exact(dec, ["reference", "field_path", "descriptor", "source_reference", "source_point"])) fail();
    if (!reference(dec.reference) || !references.has(dec.reference) || !plaintext(dec.field_path) || dec.field_path.length > 1024) fail();
    if (Object.hasOwn(dec, "source_reference") && (!reference(dec.source_reference) || !references.has(dec.source_reference) || !plaintext(dec.source_point) || dec.source_point.length > 1024)) fail();
    if (!exact(dec.descriptor, ["namespace", "key", "params", "fallback"])) fail();
    const descriptor = parseMessageDescriptor(dec.descriptor);
    if (!descriptor || format(descriptor.fallback, descriptor.params) !== row.raw) fail();
    let context, stepExport;
    if (kind !== "scalar") {
      const directory = note ? NOTE_DIR : UI_DIR, namespace = note ? "dsh-runtime-catalog-compound" : "dsh-ui-catalog-compound";
      if (descriptor.namespace !== namespace || dec.reference !== directory + "/bindings.json") fail();
      const mandatory = /* @__PURE__ */ new Set([proof.reference, CATALOG, directory + "/bindings.json", ...Array.from(locales, (l) => directory + "/locales/" + l + ".json")]);
      if (note) {
        context = noteContext(dto, field);
        if (!context || !exact(row.context, ["index", "file", "symbol", "interface"]) || !sameContext(context, row.context) || descriptor.key !== "consumer.note" || descriptor.fallback !== NOTE || !exact(descriptor.params, ["consumerName"]) || typeof descriptor.params.consumerName !== "string" || dec.field_path !== "template" || dec.source_reference !== CATALOG || dec.source_point !== "_consumers_by_interface.note") fail();
        mandatory.add(context.file);
      } else {
        const details = data(dto, "details");
        stepExport = data(details, "export");
        const types = data(details, "typesReference"), names = slots(descriptor.fallback);
        if (!uiIds.has(rid) || typeof stepExport !== "string" || !stepExport.startsWith("./") || dec.source_reference !== "packages/dsh-ui/README.md" || dec.source_point !== "_ui_usage_documentation./" + stepExport.slice(2) + ".steps." + step || dec.field_path !== "bindings." + rid + "." + field || names.length > 8 || new Set(names).size !== names.length || names.some((n, i) => n !== "code" + i) || Object.keys(descriptor.params).length !== names.length || names.some((n) => typeof descriptor.params[n] !== "string")) fail();
        mandatory.add("packages/dsh-ui/README.md");
        mandatory.add("packages/dsh-ui/package.json");
        if (types !== void 0) {
          if (!reference(types)) fail();
          mandatory.add(types);
        }
      }
      if (references.size !== mandatory.size || Array.from(mandatory).some((ref) => !references.has(ref))) fail();
      if (Object.keys(row.values).length !== locales.size) fail();
    }
    const values = {};
    for (const [locale, value] of Object.entries(row.values)) {
      if (!locales.has(locale) || !plaintext(value)) fail();
      values[locale] = value;
    }
    if (typeof values["zh-Hans"] !== "string") fail();
    result.push([rid + "\0" + field, Object.freeze({ source: proof, raw: row.raw, values: Object.freeze(values), strict: true, context: context && Object.freeze(context), stepExport })]);
  }
  if (used.size !== table.length) fail();
  return result;
}
function createDevelopmentSourcePresentation({ request, readIdentity, ensureCurrent, signal, localization }) {
  let identity = readIdentity(), dead = false, sequence = 0, active = null, saved = /* @__PURE__ */ new Map();
  function revoke() {
    sequence++;
    saved.clear();
    active?.abort();
  }
  function invalidate() {
    dead = true;
    revoke();
  }
  signal.addEventListener("abort", invalidate, { once: true });
  if (signal.aborted) invalidate();
  function current() {
    try {
      ensureCurrent();
      if (dead || signal.aborted) {
        invalidate();
        return false;
      }
      if (!identity || readIdentity() !== identity) {
        revoke();
        return false;
      }
      return true;
    } catch {
      invalidate();
      return false;
    }
  }
  return Object.freeze({
    async prepare(records) {
      const turn = ++sequence;
      saved = /* @__PURE__ */ new Map();
      active?.abort();
      const controller = new AbortController();
      active = controller;
      try {
        ensureCurrent();
        if (dead || signal.aborted) return false;
        identity = readIdentity();
        if (!current() || !Array.isArray(records) || records.length > 256 || !safe(records)) return false;
        const ids = records.map((r) => data(r, "id"));
        if (ids.some((v) => !id(v)) || new Set(ids).size !== ids.length || records.some((r) => !source(data(r, "source")))) return false;
        const next = /* @__PURE__ */ new Map();
        for (let start = 0; start < ids.length; start += 64) {
          const batch = ids.slice(start, start + 64), response = await request("/development-sources/presentation", { method: "POST", headers: { "Content-Type": "application/json", "X-DSH-Presentation-Version": "2", "X-DSH-Presentation-Features": "compound-v1" }, body: JSON.stringify({ record_ids: batch }), signal: controller.signal });
          if (!current() || turn !== sequence || controller.signal.aborted) return false;
          if (!safe(response) || ![1, 2].includes(data(response, "schema_version")) || !Array.isArray(data(response, "fields")) || response.fields.length > 512 || new TextEncoder().encode(JSON.stringify(response)).length > 1048576) throw Error("invalid_source_presentation");
          const modern = Object.hasOwn(response, "compound_format") || Object.hasOwn(response, "dependencies") || response.fields.some((r) => Object.hasOwn(r, "dependency_refs") || Object.hasOwn(r, "context"));
          if (modern) {
            for (const [key, row] of compoundRows(response, batch, new Map(records.map((r) => [data(r, "id"), r])))) {
              if (next.has(key)) throw Error("duplicate_source_presentation_field");
              next.set(key, row);
            }
            continue;
          }
          for (const row of response.fields) {
            const recordId = data(row, "record_id"), field = data(row, "field_path"), original = data(row, "raw"), proof = source(data(row, "source")), values = data(row, "values");
            if (!batch.includes(recordId) || !fields.has(field) || typeof original !== "string" || !proof || !plain3(values)) throw Error("invalid_source_presentation_field");
            const key = recordId + "\0" + field;
            if (next.has(key)) throw Error("duplicate_source_presentation_field");
            const copy2 = {};
            for (const [locale, value] of Object.entries(values)) {
              if (!locales.has(locale) || !plaintext(value)) throw Error("invalid_source_presentation_value");
              copy2[locale] = value;
            }
            if (typeof copy2["zh-Hans"] !== "string" || response.schema_version === 1 && copy2["zh-Hans"] !== original) throw Error("invalid_source_presentation_fallback");
            next.set(key, Object.freeze({ source: proof, raw: original, values: Object.freeze(copy2) }));
          }
        }
        if (!current() || turn !== sequence) return false;
        saved = next;
        return true;
      } catch {
        if (turn === sequence) saved = /* @__PURE__ */ new Map();
        return false;
      }
    },
    text(dto, field) {
      if (typeof field !== "string") return "";
      const original = raw(dto, field);
      try {
        if (!fields.has(field) && stepIndex(field) === null && noteIndex(field) === null || !current() || !safe(dto)) return original;
        const row = saved.get(data(dto, "id") + "\0" + field);
        if (!row || row.raw !== original || !same(row.source, source(data(dto, "source")))) return original;
        if (row.strict && (!strictSource(data(dto, "source")) || row.context && !sameContext(row.context, noteContext(dto, field)) || row.stepExport !== void 0 && row.stepExport !== data(data(dto, "details"), "export"))) return original;
        const locale = localization?.getLocale?.()?.effective_locale;
        return row.values[locale] ?? original;
      } catch {
        return original;
      }
    }
  });
}
function combinePresentations(slot, development) {
  return Object.freeze({ prepare: development.prepare, text: (dto, field) => field === "title" ? slot?.text(dto, "title") ?? raw(dto, "title") : development.text(dto, field) });
}

// apps/web/src/localization/dictionary.mjs
function createPlatformDictionary({ namespace, generation, base: base2, loaders }) {
  const clients = /* @__PURE__ */ new WeakMap();
  return async function register(client, locale = "zh-Hans") {
    client.getLocale();
    let state = clients.get(client);
    if (!state) {
      state = { pending: /* @__PURE__ */ new Map() };
      clients.set(client, state);
      client.setNamespaceGeneration(namespace, generation);
      client.registerBundle(namespace, generation, { schema_version: 1, namespace, locale: "zh-Hans", resource_version: generation, messages: base2 });
    }
    if (locale === "zh-Hans") return;
    if (!Object.prototype.hasOwnProperty.call(loaders, locale)) throw Error("unsupported_platform_locale");
    if (!state.pending.has(locale)) {
      const pending = loaders[locale]().then((bundle) => {
        client.getLocale();
        client.registerBundle(namespace, generation, bundle);
      });
      state.pending.set(locale, pending);
      pending.catch(() => {
        if (state.pending.get(locale) === pending) state.pending.delete(locale);
      });
    }
    await state.pending.get(locale);
  };
}

// apps/web/src/localization/hosted.mjs
var HOSTED_BASE = Object.freeze({
  "sdk.uploadCancelled": "上传已取消",
  "sdk.uploadNetwork": "上传网络中断，请核对个人空间后重试",
  "sdk.uploadTimeout": "上传超时，请核对个人空间后重试",
  "sdk.usageInvalid": "调用分类无效",
  "sdk.resourceInvalid": "资源标识无效",
  "sdk.callCancelledOrLeft": "调用已取消或页面已离开",
  "sdk.waitStopped": "已停止等待；后台处理是否结束尚未确认。",
  "sdk.executionSource": "资源执行来源不匹配",
  "sdk.testUnconfirmed": "执行已返回，但测试分类未确认；请核对结果，不要重复执行。",
  "sdk.businessPath": "插件业务接口路径无效",
  "sdk.authOverride": "认证由平台维护，不能覆盖",
  "sdk.businessMethod": "插件业务请求方法无效",
  "sdk.publishedRequired": "请从已发布资源入口打开",
  "sdk.configSource": "资源配置来源不匹配",
  "sdk.formalMissing": "资源尚无正式版本",
  "sdk.documentInvalid": "文档标识无效",
  "sdk.assetOptions": "公开资产参数无效",
  "sdk.fileInvalid": "文件引用无效",
  "sdk.requestCancelled": "请求已取消",
  "sdk.fileBytes": "文件未返回字节",
  "sdk.intakeFlagInvalid": "临时原件参数无效",
  "sdk.folderInvalid": "文件夹标识无效",
  "sdk.uploadArgs": "文件上传参数无效",
  "sdk.intakeFormat": "整理入库支持不超过2GiB（2048MiB）的.xlsx和.csv文件",
  "sdk.datasetInvalid": "数据集引用无效",
  "sdk.datasetRemoveInvalid": "数据集删除引用或摘要无效",
  "sdk.datasetConfirmInvalid": "数据集确认引用或摘要无效",
  "sdk.streamUnavailable": "声明式流接口尚未接通",
  "sdk.fileRequired": "请选择文件",
  "sdk.fileTooLarge": "单文件最多2GiB（2048MiB），未上传",
  "sdk.resumeMismatch": "重选的文件与上传记录不同，请重新选择原文件",
  "sdk.uploadExpired": "上传暂存已过期，请重新上传",
  "sdk.uploadState": "上传记录无法继续：{{state}}",
  "sdk.uploadOffset": "上传偏移回执不一致，请重新核对",
  "sdk.httpInvalid": "插件 HTTP 声明或请求无效",
  "sdk.pageLeft": "插件页面已离开",
  "sdk.httpDetailInvalid": "HTTP {{status}}：错误详情超出公开预算或格式无效",
  "sdk.streamEmpty": "流式响应为空",
  "sdk.callCancelled": "调用已取消",
  "sdk.outputInvalid": "输出文件引用无效",
  "sdk.recoveryInvalid": "上传恢复请求无效",
  "sdk.recoveryIncomplete": "上传尚未完成",
  "sdk.recoveryExpired": "上传暂存已过期，请重新上传",
  "sdk.recoveryNotOpen": "上传尚未就绪，无法继续发布",
  "page.title": "Moss Agent · 插件",
  "page.navigation": "页面显示",
  "page.themeDark": "切换到深色",
  "page.themeLight": "切换到浅色",
  "page.resourceInvalid": "资源标识无效，请从明确的已发布资源入口打开。",
  "page.pathInvalid": "声明式路径无效",
  "page.mountMissing": "插件未提供当前页面",
  "page.login": "请先登录 Moss Agent，再打开插件。",
  "page.callFailed": "插件请求失败（HTTP {{status}}），请核对权限或运行状态。",
  "error.transport": "请求中断，操作结果尚未确认，请核对当前记录；不要重复提交。",
  "ui.back": "返回能力中心",
  "ui.loading": "正在打开…",
  "ui.reload": "重新加载",
  "ui.technical": "技术详情",
  "confirm.title": "放弃修改",
  "confirm.message": "当前内容尚未保存，确定放弃修改？",
  "confirm.action": "放弃修改",
  "error.network": "无法连接服务，请检查网络或稍后重试",
  "error.open": "打开失败，请稍后重试",
  "error.stale": "账号或插件已变化，请重新进入",
  "error.accountChanged": "账号已变化，请重新进入该插件。",
  "error.front": "该能力未提供前台页面",
  "error.admin": "该能力未提供后台页面",
  "error.manifest": "插件页面声明无效",
  "error.moduleVersion": "插件页面版本无效，请刷新后重试",
  "error.mount": "插件 UI 未导出挂载函数",
  "identity.method": "所选页面方法与当前装载声明不一致，请刷新插件信息后重试。",
  "identity.login": "登录已失效，请重新登录后打开该页面。",
  "identity.denied": "当前账号没有访问该专业页面的权限。",
  "identity.missing": "未找到该专业页面或接口，请刷新插件信息后重试。",
  "identity.unavailable": "专业页面暂不可用，尚未确定原因，请重试或查看技术详情。",
  "identity.failed": "专业页面加载失败，请重试或查看技术详情。",
  "runtime.starting": "插件启动尚未完成，请稍后重新加载。",
  "runtime.stopped": "插件已停用，专业页面暂不可用；请在插件治理中查看启用状态。",
  "runtime.quarantined": "插件已隔离，专业页面暂不可用；请在插件治理中查看隔离状态。",
  "runtime.failed": "插件启动失败，专业页面暂不可用；请在插件治理中查看运行原因。",
  "runtime.ready": "插件正在运行，但专业页面加载失败，请重试或查看技术详情。",
  "runtime.degraded": "插件运行状态异常，专业页面加载失败，请查看运行原因或重试。",
  "error.callLogin": "登录已失效，请重新登录后核对当前记录（HTTP {{status}}）",
  "error.callDenied": "当前账号无权执行，请联系管理员核对权限（HTTP {{status}}）",
  "error.callFailed": "服务未能完成请求，请稍后核对当前记录状态；不要重复提交（HTTP {{status}}）",
  "error.receiptMissing": "服务未返回有效回执，请联系管理员核对接口；未确认操作成功（HTTP {{status}}）",
  "error.receiptFormat": "服务响应格式异常，未确认操作成功，请核对当前记录状态（HTTP {{status}}）",
  "error.receiptInvalid": "服务未返回有效回执，未确认操作成功（HTTP {{status}}）",
  "error.request": "请求失败（HTTP {{status}}）",
  "error.authorization": "客户端授权未保存",
  "error.fileMissing": "缺少文件标识",
  "error.fileDenied": "文件不存在或无权访问",
  "error.download": "下载失败，请稍后重试",
  "error.container": "个人设置页面容器无效",
  "error.storage": "空间管理入口尚未接通（service_not_ready）",
  "error.processing": "文件处理入口尚未就绪",
  "error.binding": "主程序未提供专业会话绑定刷新",
  "tech.identity": "页面身份接口 HTTP {{status}}",
  "tech.code": "错误：{{value}}",
  "tech.state": "运行状态：{{value}}",
  "tech.version": "实际装载版本：{{value}}",
  "tech.original": "原始错误：{{value}}",
  "renderer.unavailable": "展示入口不可用",
  "renderer.readFailed": "展示入口读取失败（{{status}}）",
  "renderer.undeclared": "插件未声明展示入口",
  "renderer.export": "插件未导出声明的展示入口",
  "renderer.lifecycle": "插件展示生命周期不完整",
  "renderer.account": "登录身份已变化，请重新打开页面。",
  "renderer.reload": "重新加载展示",
  "renderer.retry": "重试",
  "error.streamFailed": "研究调用未完成，请查看当前记录",
  "error.streamInvalid": "调用事件流无效，请核对当前记录",
  "slot.closed": "挂载入口已关闭或身份已改变",
  "slot.export": "挂载位未导出挂载函数",
  "slot.requestFailed": "请求失败（{{status}}）",
  "slot.downloadFailed": "下载失败（{{status}}）",
  "slot.catalogFailed": "挂载入口读取失败（{{status}}）",
  "slot.catalogInvalid": "挂载入口数据无法读取，请重试。",
  "slot.catalogUnavailable": "挂载入口读取失败，请重试。",
  "slot.callFailed": "请求失败（HTTP {{status}}）",
  "share.closed": "分享入口已关闭或身份已改变",
  "share.unavailable": "当前未提供可用的分享入口，请在插件治理核对启用状态。",
  "share.multiple": "发现多个分享提供方，请在插件治理核对声明。",
  "share.invalid": "分享入口声明无效",
  "share.export": "分享提供方未导出声明入口",
  "share.action": "分享"
});
var registerHosted = createPlatformDictionary({ namespace: "platform.hosted", generation: "hosted-v6", base: HOSTED_BASE, loaders: {
  "en": () => import("./hosted-en.js").then((module) => module.default),
  "zh-Hant": () => import("./hosted-zh-Hant.js").then((module) => module.default),
  "es": () => import("./hosted-es.js").then((module) => module.default),
  "fr": () => import("./hosted-fr.js").then((module) => module.default),
  "de": () => import("./hosted-de.js").then((module) => module.default),
  "pt-BR": () => import("./hosted-pt-BR.js").then((module) => module.default),
  "ja": () => import("./hosted-ja.js").then((module) => module.default),
  "ru": () => import("./hosted-ru.js").then((module) => module.default),
  "ar": () => import("./hosted-ar.js").then((module) => module.default),
  "ko": () => import("./hosted-ko.js").then((module) => module.default)
} });

// apps/web/src/localization/hosted-error.mjs
import { attachMessageDescriptor, parseMessageDescriptor as parseMessageDescriptor2 } from "../_api-client.js";
var hostErrorMessages = /* @__PURE__ */ new WeakMap();
var sdkRestricted = (md) => md?.namespace === "platform.hosted" && (md.key?.startsWith("sdk.") || ["error.streamInvalid", "error.streamFailed"].includes(md.key));
function hostedMessage(key, params = {}) {
  if (!Object.hasOwn(HOSTED_BASE, key)) throw Error("unknown_hosted_message");
  return { namespace: "platform.hosted", key, params, fallback: HOSTED_BASE[key] };
}
function withHostedMessage(error2, key, params = {}) {
  try {
    const before = error2.message_descriptor;
    const result = attachMessageDescriptor(error2, { message_descriptor: hostedMessage(key, params) });
    if (before === void 0 && result.message_descriptor) hostErrorMessages.set(result, { message: result.message, descriptor: result.message_descriptor });
  } catch {
  }
  return error2;
}
function hostedError(key, params = {}, message = HOSTED_BASE[key]) {
  return withHostedMessage(new Error(message), key, params);
}
function identityFailure(status, body, runtime, pluginId) {
  const statusKeys = { 400: "identity.method", 401: "identity.login", 403: "identity.denied", 404: "identity.missing" };
  const states = ["starting", "stopped", "quarantined", "failed", "ready", "degraded"];
  const key = statusKeys[status] || (status === 503 ? states.includes(runtime?.state) ? "runtime." + runtime.state : "identity.unavailable" : "identity.failed");
  const error2 = withHostedMessage(attachMessageDescriptor(Object.assign(new Error(HOSTED_BASE[key]), { httpStatus: status }), body, { expectedNamespace: pluginId }), key);
  const code = body?.error?.code || (typeof body?.detail === "string" ? body.detail : "");
  error2.hostedTech = [
    hostedMessage("tech.identity", { status }),
    ...code ? [hostedMessage("tech.code", { value: String(code).slice(0, 500) })] : [],
    ...runtime?.state ? [hostedMessage("tech.state", { value: runtime.state })] : [],
    ...runtime?.version ? [hostedMessage("tech.version", { value: runtime.version })] : []
  ];
  return error2;
}
function describeHostedError(value, options = {}) {
  const { getSdkErrorMessage, expectedNamespace } = options;
  const error2 = value instanceof Error || value && typeof value === "object" ? value : new Error(String(value ?? ""));
  const raw2 = String(error2.message ?? value ?? "");
  const tech = Array.isArray(error2.hostedTech) ? error2.hostedTech : raw2 ? [hostedMessage("tech.original", { value: raw2 })] : [];
  let proof;
  try {
    proof = getSdkErrorMessage?.(error2);
  } catch {
    return { user: raw2, tech };
  }
  if (proof === null) return { user: raw2, tech };
  if (proof !== void 0) return { user: proof, tech };
  let md, descriptor;
  try {
    descriptor = error2.message_descriptor;
    md = parseMessageDescriptor2(descriptor);
  } catch {
    return { user: raw2, tech };
  }
  if (descriptor !== void 0 && !md) return { user: raw2, tech };
  if (sdkRestricted(md)) {
    const own = hostErrorMessages.get(error2);
    const hostProof = own && own.message === raw2 && own.descriptor === error2.message_descriptor && !md.key.startsWith("sdk.");
    return { user: hostProof ? error2 : raw2, tech };
  }
  if (md && Object.prototype.hasOwnProperty.call(options, "expectedNamespace") && md.namespace !== expectedNamespace) {
    const own = hostErrorMessages.get(error2);
    if (!own || own.message !== raw2 || own.descriptor !== error2.message_descriptor) return { user: raw2, tech };
  }
  return { user: error2, tech };
}
export {
  HOSTED_BASE,
  combinePresentations,
  createDevelopmentSourcePresentation,
  createLocalizationHost,
  describeHostedError,
  hostedError,
  hostedMessage,
  identityFailure,
  registerHosted,
  withHostedMessage
};
