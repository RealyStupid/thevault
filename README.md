# The Vault
A custodial wallet website and discord bot made to manage your cryptocurrency!

### Things you can do:
- creating accounts/wallets
- trade crypto with other users
- tip each other through discord!
- escrow
- ensure security
- allow discord mods to create giveaways
- instant swapping! turning one crypto into another
- status tracker, price alerts, and much more
- a practice "paper trade" mode for people who want to test out the bot without losing any real money!
- creating scheduled payments, spending, and loans!
- API interface to allow the merchants to automate actions apon delivery and so on!

and much more!

### Developer documentation
- [Local and production setup tutorial](./botNapi/docs/setup.md)
- [Core modules and architecture](./botNapi/docs/core.md)
- [Configuration](./botNapi/docs/config.md)
- [Database](./botNapi/docs/database.md)
- [Security](./botNapi/docs/security.md)
- [Logging](./botNapi/docs/logging.md)
- [Custodial crypto and ledger](./botNapi/docs/crypto.md)
- [Mainnet readiness: required work and release gates](./botNapi/todo/mainnet-readiness.md)

### things we need to do rn:
|tasks|description|status|
|-|-|-|
|hookup database|obviously we need to hook up a database for the bot and crypto and such|started, not complete, close to finishing|
|make accounts|a way to create accounts on the website|mostly there|
|crypto core|a core component allowing the creation of wallets, sending, recieving, and so much more|somewhat done but not at all|
|strict kyc and AML|needed for compliance|not there at all|
|send/recieve| send and recieve money to the wallets|mostly there|
|tipping|Through discord itself, send crypto to users|[nope not yet]|