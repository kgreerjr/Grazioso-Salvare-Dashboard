# explain() results

10000 records in aac.animals, MongoDB 9.0.8, 200 timed runs per query

| Rescue | Query | Stage | Returned | Keys examined | Docs examined | Median ms |
|---|---|---|---|---|---|---|
| water | v1.0 regex, no index | COLLSCAN | 17 | 0 | 10000 | 4.293 |
| water | v1.0 regex, new index | IXSCAN | 17 | 552 | 200 | 0.718 |
| water | v2.0 breed_tags, new index | IXSCAN | 17 | 21 | 17 | 0.200 |
| mountain | v1.0 regex, no index | COLLSCAN | 19 | 0 | 10000 | 3.903 |
| mountain | v1.0 regex, new index | IXSCAN | 19 | 698 | 272 | 1.076 |
| mountain | v2.0 breed_tags, new index | IXSCAN | 19 | 26 | 19 | 0.353 |
| disaster | v1.0 regex, no index | COLLSCAN | 28 | 0 | 10000 | 4.444 |
| disaster | v1.0 regex, new index | IXSCAN | 28 | 870 | 389 | 1.423 |
| disaster | v2.0 breed_tags, new index | IXSCAN | 28 | 35 | 28 | 0.704 |
