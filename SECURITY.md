# Security policy

## Report a problem privately

Use [Report a vulnerability](https://github.com/webinadvance/zytto/security/advisories/new). Only the maintainers can read it. **Don't open a public issue** for these:

- a way around the proxy, so that requests reach the provider without being checked
- a way for a web page, document or tool result to make Zytto reveal values that it hides
- access to the local proxy, the saved choices or the key by another user or program that should not have it
- a problem in the installers or in how releases are published

Describe the steps with **invented data only**. Never send real documents, keys or session logs. Include the output of `zytto update` or the version shown when a session starts, your system, and the client you use.

This is a small project without a fixed response time. You will get an answer as soon as possible, and credit in the release notes if you want it.

## What belongs in a normal issue

Detection is not perfect: a name or number that is not recognized is expected to happen, and is described under [Limits](README.md#limits). Report it with the "Missed or masked by mistake" form and an invented example of the same shape.

## Supported versions

Zytto is in beta. Only the newest version gets fixes. Run `zytto update` first.
