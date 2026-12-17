# Roadmap

The current release is a prototype: it works end to end on a synthetic clip and was accepted once on a private practice clip. The steps below are what would make it a tool someone else can rely on. None of them is a result yet.

1. **A measured check on a new recording session.** On a previously unused session recorded by Vansh Verma, which played no part in building the cues: attempts missed, false alerts, and review time against logging by hand.
2. **Version 1.0.0.** The prototype label stays until that check is recorded with its results and its limits and Vansh Verma has approved the release. The stable release also brings a short screen recording of a full review and makes the Python package metadata (which still reads 0.1.0) agree with the release version.
3. **Two-reviewer study.** The designed workflow study: two reviewers, four clips each, manual against assisted review, with timing and accuracy.
4. **More camera positions.** Suggestions currently assume a fixed portrait view with a calibrated rim. Test landscape and off-centre views and say where the cues stop working.
5. **Learned tracker.** The learned detector stays an experimental extension outside the release until it has been evaluated on footage it has not seen.

Not planned: automatic statistics without human confirmation. Every counted shot is confirmed by a person.
