# Security

Please report vulnerabilities [privately on GitHub](https://github.com/insearcher/call-meat/security/advisories/new), not in a public issue. Only the latest release gets fixes.

The most serious problems would be a request that calls anyone but the configured owner, access to the two saved sign-ins, or the sign-in screen being reachable from another computer.

If someone may have copied your `data` volume, end the sessions in ChatGPT (**Settings → Security**) and in the second account's Telegram (**Settings → Devices**), then run `call-meat login` for both.
