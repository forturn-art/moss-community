# Document count 1.0.1

The platform starts a stateless isolated process for this plugin on explicit activation. The host supplies the account principal to `invoke(payload, principal)`. Input and output belong to that call. The plugin reads only the supplied text, has no external permissions, and retains no account data. Its identifier is `market-document-check`. A call with `{"action":"count","text":"Moss"}` returns four Unicode code points. Use the administrative plugin invocation or an authorized explicit host caller. This version does not expose a conversational tool or advertise a cross-plugin service.

The process contract targets runtime 0.3.7. The callable and count algorithm remain compatible with the standalone public 1.0.0 example. Source and the complete AGPL license accompany the package.
