# Wake serial restore without giving events placement authority

A window that appears just after a query used to wait for the next 400 ms poll. A read-only event
stream can shorten that observation delay without dispatching more than one group at once. Full
window lists, not IDs from events, remain the source for placement. Fresh prelaunch lists protect
windows that opened since planning. Excess or incomplete arrivals fence later same-app groups;
they do not cause a retry. A single same-app manual arrival after launch remains indistinguishable.

In a fabricated timeline of twelve serial launches, each mapping at 100 ms, the same actions take
4.8 simulated seconds with polling and 1.2 with matching wakes. This tests detection latency,
not desktop startup performance. The receipt separates collection from dispatch and placement.
Workspace-only placement omits focus-dependent arrangement and the report opener, not activation
at application launch. No compositor effect is needed to test these boundaries.
