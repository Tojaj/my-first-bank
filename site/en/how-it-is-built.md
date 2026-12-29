# How it is built

My First Bank is a small app, but it handles money of a family, so it is built with some care.
This section is for developers. You don't need it to use the app.

- The rules about money and time are plain Python that knows nothing about Django or the database.
  An automatic check keeps it that way.
- There is a [written specification](../../web-spec/product-specification-my-first-bank-web.md) in which every rule has an ID. The
  names of the tests carry these IDs, so one can see which rule a test is about.
- AI agents write the code from GitHub issues, and they write the failing test first.
- One person, the owner of the repository, decides what gets merged.

The pages:

- [Architecture](../../ARCHITECTURE.md): the parts of the app and the rules that keep it correct.
- [Threat model](../../THREAT_MODEL.md): what is protected, against whom, and what is not.
- [Decision records](decisions.md): the larger decisions and why they were taken.
- [Development strategy](../../docs/development-strategy.md): who does what, and how work is done
  test first.
- [Engineering environment](../../docs/engineering-environment.md): the checks that every change
  has to pass.

The code, the tests and the specification are
[on GitHub](https://github.com/Tojaj/my-first-bank).
