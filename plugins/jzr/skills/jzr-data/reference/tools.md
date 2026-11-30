# jzr top-level commands

## jzr jwt

```text
Usage: jzr jwt [OPTIONS] [TOKEN]

  Decode a JWT and check its times and HMAC signature.

  TOKEN may start with "Authorization: Bearer"; without TOKEN (or with -) it is read
  from stdin. Decoding never proves a token is genuine: give the secret with --secret-
  env or --secret-file (never on the command line) to check an HMAC signature.

Options:
  --secret-env NAME   Check an HS256/384/512 signature with the secret in this
                      environment variable.
  --secret-file FILE  Check the signature with the secret in this file (one final line
                      break is dropped).
  --require-valid     Exit 1 when the token is expired, not yet valid, or its signature
                      is invalid.
  --json              Print the result as JSON.
```

Examples:

- `jzr jwt - --json` - decodes a token from stdin
- `jzr jwt - --secret-env JWT_SECRET --require-valid` - checks the signature and times
