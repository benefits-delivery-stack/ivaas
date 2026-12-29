# Changelog

## [1.1.0](https://github.com/benefits-delivery-stack/ivaas/compare/ivaas-v1.0.0...ivaas-v1.1.0) (2026-12-29)


### Features

* Add db-baseline utility ([#78](https://github.com/benefits-delivery-stack/ivaas/issues/78)) ([4fdf553](https://github.com/benefits-delivery-stack/ivaas/commit/4fdf55327688b2e4695d08cbf7ab219e76ac29c9))

## [1.0.0](https://github.com/benefits-delivery-stack/ivaas/compare/ivaas-v0.1.0...ivaas-v1.0.0) (2026-12-28)


### Features

* Add ability to acknowledge receipt of VMI files via S3 TransmissionComplete events ([#65](https://github.com/benefits-delivery-stack/ivaas/issues/65)) ([b18bd61](https://github.com/benefits-delivery-stack/ivaas/commit/b18bd6191480607a86b243e0b64fcbae1161f9ea))
* Add DPW adapter header validation ([#56](https://github.com/benefits-delivery-stack/ivaas/issues/56)) ([354998a](https://github.com/benefits-delivery-stack/ivaas/commit/354998ab0dff21047875bd23254c75af59a4cb08))
* add DPW document delivery ([#72](https://github.com/benefits-delivery-stack/ivaas/issues/72)) ([6589308](https://github.com/benefits-delivery-stack/ivaas/commit/6589308ba8d0e7983a75575445427863fdab962f))
* Add DPW VMI create invitation endpoint ([#80](https://github.com/benefits-delivery-stack/ivaas/issues/80)) ([cb419fd](https://github.com/benefits-delivery-stack/ivaas/commit/cb419fde61f26cbc53329a1a12735e4118af8957))
* Add DPW webhook body validation ([#60](https://github.com/benefits-delivery-stack/ivaas/issues/60)) ([e62c9d9](https://github.com/benefits-delivery-stack/ivaas/commit/e62c9d9b124106275527e02eb41788fa2f942b18))
* add DPW webhook receiver skeleton ([#52](https://github.com/benefits-delivery-stack/ivaas/issues/52)) ([6b98660](https://github.com/benefits-delivery-stack/ivaas/commit/6b98660c5194d79160069149ce7b5dc09da35463))
* Add FakeCloud for AWS emulation  ([#64](https://github.com/benefits-delivery-stack/ivaas/issues/64)) ([c768d2f](https://github.com/benefits-delivery-stack/ivaas/commit/c768d2f4b59fcb49b2e2c22fe2305bf91498e4f9))
* Add health check middleware ([#29](https://github.com/benefits-delivery-stack/ivaas/issues/29)) ([af30e36](https://github.com/benefits-delivery-stack/ivaas/commit/af30e36cd8318c71e33366fb6f4a138a0d5faa24))
* Add support for (with example) webhook adapters ([#44](https://github.com/benefits-delivery-stack/ivaas/issues/44)) ([8818617](https://github.com/benefits-delivery-stack/ivaas/commit/881861765f0f3ea25b335690cd1e613d94b900fb))
* Add test vmi webhook fixtures with Makefile triggers ([#50](https://github.com/benefits-delivery-stack/ivaas/issues/50)) ([cbee0c2](https://github.com/benefits-delivery-stack/ivaas/commit/cbee0c28632ec089047d426abfca1c373d4f40a0))
* Add unauthenticated verification endpoint and logging ([#12](https://github.com/benefits-delivery-stack/ivaas/issues/12)) ([34d1619](https://github.com/benefits-delivery-stack/ivaas/commit/34d161910a8baa6bc6507ee2282a2ff9ed5d7185))
* **authentication:** Add Cognito based authentication and test connection endpoint  ([#17](https://github.com/benefits-delivery-stack/ivaas/issues/17)) ([0856a28](https://github.com/benefits-delivery-stack/ivaas/commit/0856a287319fc160c20535e3ca21718976f65c3e))
* Configure CDLE adapter to point to mock Snowflake server ([#9](https://github.com/benefits-delivery-stack/ivaas/issues/9)) ([40d8a14](https://github.com/benefits-delivery-stack/ivaas/commit/40d8a1493b0774fe7e697c2ae8b3b20a0ff10776))
* Ensure ascii characters in logs ([#54](https://github.com/benefits-delivery-stack/ivaas/issues/54)) ([b811e1d](https://github.com/benefits-delivery-stack/ivaas/commit/b811e1d30ef216360ea19d1c4e15b6b1742c3b18))
* Error log for all adapter error statuses except NO_DATA ([#42](https://github.com/benefits-delivery-stack/ivaas/issues/42)) ([95ee93e](https://github.com/benefits-delivery-stack/ivaas/commit/95ee93eefe3e1e993a14daa2d3a7735a1763584a))
* Handle VMI webhook events by forwarding to program-configured endpoint ([#59](https://github.com/benefits-delivery-stack/ivaas/issues/59)) ([450d0ed](https://github.com/benefits-delivery-stack/ivaas/commit/450d0ed0ba3e012e017fc02fd1546143bdcaa2d4))
* Implement Adapter registry layer compatible with private-source adapters ([#8](https://github.com/benefits-delivery-stack/ivaas/issues/8)) ([c7a528a](https://github.com/benefits-delivery-stack/ivaas/commit/c7a528a135283ed6356afa6d374ac4567e14459a))
* **IV-127:** Build out adapter "engine" for orchestrating adapter invokation with Circuit Breaker and Retry policies ([#16](https://github.com/benefits-delivery-stack/ivaas/issues/16)) ([89cd86f](https://github.com/benefits-delivery-stack/ivaas/commit/89cd86f663727132661cf887656f44aa549481f0))
* **IV-225:** Invoke adapter engine from api endpoint request ([#22](https://github.com/benefits-delivery-stack/ivaas/issues/22)) ([1720ed4](https://github.com/benefits-delivery-stack/ivaas/commit/1720ed41705b106d52ba6b32f7735026d88a15b6))
* **IV-226:** Pass in necessary configurations for CDLE adapter authentication ([#23](https://github.com/benefits-delivery-stack/ivaas/issues/23)) ([bf16ba9](https://github.com/benefits-delivery-stack/ivaas/commit/bf16ba9fce1d8dae25d37cc6dcfe50f06ff4d527))
* **IV-266:** Set up DPW VMI adapter configuration for program routing ([#53](https://github.com/benefits-delivery-stack/ivaas/issues/53)) ([b67e663](https://github.com/benefits-delivery-stack/ivaas/commit/b67e6635e5226d6df00045fb73efe5a81c6e0de4))
* Pass environment name through to CDLE adapter ([#13](https://github.com/benefits-delivery-stack/ivaas/issues/13)) ([cb7fb22](https://github.com/benefits-delivery-stack/ivaas/commit/cb7fb2262e3206f6b2b781b08634b59c510fff97))
* Pass request and auth properties through to adapters via ivaas-core ([#21](https://github.com/benefits-delivery-stack/ivaas/issues/21)) ([15e45ef](https://github.com/benefits-delivery-stack/ivaas/commit/15e45efd95160c43c12c112c5bcb42acef8dd087))
* **setup:** Setup hello world django app ([#2](https://github.com/benefits-delivery-stack/ivaas/issues/2)) ([97f869e](https://github.com/benefits-delivery-stack/ivaas/commit/97f869e6b2e9bda3fb48f66b3a0d745a8eed6fce))
* Update VMI adapter webhook logging & add test utility ([#62](https://github.com/benefits-delivery-stack/ivaas/issues/62)) ([005a139](https://github.com/benefits-delivery-stack/ivaas/commit/005a139a72ec622d00e8eec669b55fb699fd19e4))


### Bug Fixes

* Add local placeholder value for required prop ([#63](https://github.com/benefits-delivery-stack/ivaas/issues/63)) ([223927c](https://github.com/benefits-delivery-stack/ivaas/commit/223927c34d452b72b796067693107aeffaca1188))
* Add user agent to e2e test ([#66](https://github.com/benefits-delivery-stack/ivaas/issues/66)) ([d80051d](https://github.com/benefits-delivery-stack/ivaas/commit/d80051dc39f7943c79291c772a6bf81e5d537a1e))
* Use HttpResponseBase for middleware type hints ([#31](https://github.com/benefits-delivery-stack/ivaas/issues/31)) ([a9141f3](https://github.com/benefits-delivery-stack/ivaas/commit/a9141f3f38cf6ac219453790a3d5665ee05a8a7b))


### Documentation

* Add API management strategy ([#28](https://github.com/benefits-delivery-stack/ivaas/issues/28)) ([671902e](https://github.com/benefits-delivery-stack/ivaas/commit/671902e8d7d5480e61c736d4fc0bd6cdb9f5b707))
* Add database user ADRs ([#55](https://github.com/benefits-delivery-stack/ivaas/issues/55)) ([4bb5cec](https://github.com/benefits-delivery-stack/ivaas/commit/4bb5cec0a119a85cfe4cd0b47e6a764f757aec00))
* add detail to README ([#35](https://github.com/benefits-delivery-stack/ivaas/issues/35)) ([3753047](https://github.com/benefits-delivery-stack/ivaas/commit/375304750abd1c6077fd3e31cbaa5403bce435f4))
* Add initial data flow diagram ([#7](https://github.com/benefits-delivery-stack/ivaas/issues/7)) ([a469762](https://github.com/benefits-delivery-stack/ivaas/commit/a469762ad171862d96153af5f2ff09d5b84ba4fc))
* Add initial data flow diagram for DPW Verify My Income adapter ([#37](https://github.com/benefits-delivery-stack/ivaas/issues/37)) ([29c3da1](https://github.com/benefits-delivery-stack/ivaas/commit/29c3da150c367ad063af49a3c31c8ec32180370c))
* Add Initial DPW VMI Adapter Open API Spec ([#46](https://github.com/benefits-delivery-stack/ivaas/issues/46)) ([cbd5991](https://github.com/benefits-delivery-stack/ivaas/commit/cbd59917166515736e273ecad210d4641820f1d4))
* Add open-api-spec draft for program-facing endpoints ([#3](https://github.com/benefits-delivery-stack/ivaas/issues/3)) ([27c46fb](https://github.com/benefits-delivery-stack/ivaas/commit/27c46fbaba00362d0cbe2863afb8a56a885f6ea0))
* Add reusable api key generation and documentation ([#48](https://github.com/benefits-delivery-stack/ivaas/issues/48)) ([7407d71](https://github.com/benefits-delivery-stack/ivaas/commit/7407d7160cd6012645944faa01d459fd7b15e726))
* Align API docs and generated API spec ([#57](https://github.com/benefits-delivery-stack/ivaas/issues/57)) ([058bd1a](https://github.com/benefits-delivery-stack/ivaas/commit/058bd1a570065c6791799b6938e703d92ed12fe0))
* change license to Apache 2.0 ([#45](https://github.com/benefits-delivery-stack/ivaas/issues/45)) ([f2b3e4b](https://github.com/benefits-delivery-stack/ivaas/commit/f2b3e4b18ef92b097fa56568a1a7652b2b2e37d5))
* Make ACCOUNT_IDENTIFIER env configuration more clear ([#33](https://github.com/benefits-delivery-stack/ivaas/issues/33)) ([48cc4b6](https://github.com/benefits-delivery-stack/ivaas/commit/48cc4b648c0be71667ef7c67baee11e95f745307))
* Make data-flow diagram adapter-agnostic ([#41](https://github.com/benefits-delivery-stack/ivaas/issues/41)) ([114739d](https://github.com/benefits-delivery-stack/ivaas/commit/114739d11e2975353b299cab140930eb8ec8ed63))
* provide basic advice for collaboration ([#32](https://github.com/benefits-delivery-stack/ivaas/issues/32)) ([d30d01c](https://github.com/benefits-delivery-stack/ivaas/commit/d30d01c92bdfd32b241eb1b4583a3d57a94bf344))
* Update README with tool links and github markdown alert syntax ([#4](https://github.com/benefits-delivery-stack/ivaas/issues/4)) ([bdf7326](https://github.com/benefits-delivery-stack/ivaas/commit/bdf73264c2616b5a201cf3c4cde0edffdea342b0))


### Internal Updates

* **actions:** Prepare repository for requiring github actions status checks ([#51](https://github.com/benefits-delivery-stack/ivaas/issues/51)) ([fd55a8b](https://github.com/benefits-delivery-stack/ivaas/commit/fd55a8bd0ab1b11050f4f402dc4aa36b32c8c001))
* add dpw network debugging logs ([#70](https://github.com/benefits-delivery-stack/ivaas/issues/70)) ([c3f8718](https://github.com/benefits-delivery-stack/ivaas/commit/c3f87183a9368de59a9d3dfe335830c53952b71c))
* Add make target for django secret key ([#15](https://github.com/benefits-delivery-stack/ivaas/issues/15)) ([05ac0c2](https://github.com/benefits-delivery-stack/ivaas/commit/05ac0c213887f8e4a9e707246a123cef09db29ec))
* Add PII redaction backup for logging ([#25](https://github.com/benefits-delivery-stack/ivaas/issues/25)) ([517fba6](https://github.com/benefits-delivery-stack/ivaas/commit/517fba6949bd884d203f3dc29a82ed5790c42685))
* Add testing strategy & initial smoke test setup ([#34](https://github.com/benefits-delivery-stack/ivaas/issues/34)) ([ea07f2b](https://github.com/benefits-delivery-stack/ivaas/commit/ea07f2bea428d0581c9c370dd12bd67b9f488762))
* **ci:** Add release please config ([#69](https://github.com/benefits-delivery-stack/ivaas/issues/69)) ([6050841](https://github.com/benefits-delivery-stack/ivaas/commit/6050841ed2ed495872ba9c2883945264521e9bef))
* **ci:** Only run unit tests in CI, not pre-push ([#5](https://github.com/benefits-delivery-stack/ivaas/issues/5)) ([0f49160](https://github.com/benefits-delivery-stack/ivaas/commit/0f4916009fa6adcb341b3f4a93b449ab4c4000da))
* Combine request metadata into a request "context" object ([#24](https://github.com/benefits-delivery-stack/ivaas/issues/24)) ([0951e1b](https://github.com/benefits-delivery-stack/ivaas/commit/0951e1b42df4f6ed2f1e6b82df8659a5915569cb))
* Dependency security updates ([#40](https://github.com/benefits-delivery-stack/ivaas/issues/40)) ([ddd020c](https://github.com/benefits-delivery-stack/ivaas/commit/ddd020c97b8f0d00d9195009665910f2e5cec296))
* **deps:** Add sqlparse version constraint ([#14](https://github.com/benefits-delivery-stack/ivaas/issues/14)) ([97d399f](https://github.com/benefits-delivery-stack/ivaas/commit/97d399f59ffe973dcfd213e5394687f15c7f5ba7))
* **deps:** Bump filelock from 3.32.2 to 4.2.1 in /income-verification-api ([#43](https://github.com/benefits-delivery-stack/ivaas/issues/43)) ([fb69e6b](https://github.com/benefits-delivery-stack/ivaas/commit/fb69e6b89e9cfea296ff40a6105853d105348e76))
* **deps:** Bump filelock from 4.2.1 to 4.3.0 in /income-verification-api ([#76](https://github.com/benefits-delivery-stack/ivaas/issues/76)) ([230b09f](https://github.com/benefits-delivery-stack/ivaas/commit/230b09faa21e0790d265c9772bd8f75630b89975))
* **deps:** Bump pyjwt from 2.13.0 to 2.15.0 in /income-verification-api ([#27](https://github.com/benefits-delivery-stack/ivaas/issues/27)) ([9c796f2](https://github.com/benefits-delivery-stack/ivaas/commit/9c796f2f3d21e719d94e8cee1cfeb8756eab452a))
* **deps:** Bump sqlparse from 0.6.0 to 0.6.1 in /income-verification-api ([#87](https://github.com/benefits-delivery-stack/ivaas/issues/87)) ([c133d83](https://github.com/benefits-delivery-stack/ivaas/commit/c133d830ea38fe9466f978ff73130b5abe0fa6a0))
* **deps:** Bump virtualenv from 21.7.1 to 21.7.13 in /income-verification-api ([#30](https://github.com/benefits-delivery-stack/ivaas/issues/30)) ([46a15e8](https://github.com/benefits-delivery-stack/ivaas/commit/46a15e83a494f6ebab3af5b7013bcb31025a8857))
* **deps:** Bump virtualenv from 21.7.13 to 21.14.13 in /income-verification-api ([#38](https://github.com/benefits-delivery-stack/ivaas/issues/38)) ([6c59451](https://github.com/benefits-delivery-stack/ivaas/commit/6c59451f3c929bf0023deac4f28333316076b5ed))
* **deps:** Update base docker image ([#58](https://github.com/benefits-delivery-stack/ivaas/issues/58)) ([4f49081](https://github.com/benefits-delivery-stack/ivaas/commit/4f490817ae132a500ee4ebe813ad3a5c623ef01a))
* **deps:** Update base docker image packages ([#82](https://github.com/benefits-delivery-stack/ivaas/issues/82)) ([f219787](https://github.com/benefits-delivery-stack/ivaas/commit/f2197878a25487f52285a16628fb842d176c5a33))
* **deps:** Update base image and packages ([#68](https://github.com/benefits-delivery-stack/ivaas/issues/68)) ([834e2d6](https://github.com/benefits-delivery-stack/ivaas/commit/834e2d62361afaf19cd59bcd909ffbe56d432a8a))
* **deps:** Update base image and packages ([#77](https://github.com/benefits-delivery-stack/ivaas/issues/77)) ([9f2cdd5](https://github.com/benefits-delivery-stack/ivaas/commit/9f2cdd5797ab24a45853e4ef6e6b6f8433352032))
* **deps:** Update libc version ([#79](https://github.com/benefits-delivery-stack/ivaas/issues/79)) ([ded938d](https://github.com/benefits-delivery-stack/ivaas/commit/ded938ded135ca0cb32a41d540c7f7ad15dc5b4e))
* **deps:** Update to Python 3.14.10 ([#49](https://github.com/benefits-delivery-stack/ivaas/issues/49)) ([b91acdf](https://github.com/benefits-delivery-stack/ivaas/commit/b91acdf28b361c529bb32e63d2e11df487a9ccc0))
* **deps:** Update to Python 3.14.11, uv 0.13.17 ([#88](https://github.com/benefits-delivery-stack/ivaas/issues/88)) ([8005367](https://github.com/benefits-delivery-stack/ivaas/commit/80053673abb82801989e1264fdf786830f9a3286))
* **deps:** Update zlib version ([#61](https://github.com/benefits-delivery-stack/ivaas/issues/61)) ([f5bedb0](https://github.com/benefits-delivery-stack/ivaas/commit/f5bedb080d9df46ce2783e4bb21db45330d29271))
* **deps:** Upgrade to Django 6.1.4 ([#75](https://github.com/benefits-delivery-stack/ivaas/issues/75)) ([3e3e788](https://github.com/benefits-delivery-stack/ivaas/commit/3e3e7881e4280a0e096c8342666c595d0de51dad))
* **meta:** Rename CO's adapters repository ([#11](https://github.com/benefits-delivery-stack/ivaas/issues/11)) ([84f8955](https://github.com/benefits-delivery-stack/ivaas/commit/84f8955e990df2efe20544a4ee880a14c37fa0df))
* Relax requires-python constraint ([#20](https://github.com/benefits-delivery-stack/ivaas/issues/20)) ([097f37e](https://github.com/benefits-delivery-stack/ivaas/commit/097f37ebf8d1ddaea30487da0ea3b53c97ec5e6e))
* rename `agency` to `program` for accuracy ([#36](https://github.com/benefits-delivery-stack/ivaas/issues/36)) ([9e0f6ee](https://github.com/benefits-delivery-stack/ivaas/commit/9e0f6ee790beb8e395664856ae461443717bd472))
* **setup:** Add initial repository tooling setup ([#1](https://github.com/benefits-delivery-stack/ivaas/issues/1)) ([171441b](https://github.com/benefits-delivery-stack/ivaas/commit/171441b784b90e8eee9bf0370dcfd878bc52ed59))
* **setup:** Dockerize the Django app ([#6](https://github.com/benefits-delivery-stack/ivaas/issues/6)) ([8152a29](https://github.com/benefits-delivery-stack/ivaas/commit/8152a293671596a20725b35a77609edff5e480b0))
* Unify all adapter types and require adapters to declare and own their own endpoints as Django apps ([#71](https://github.com/benefits-delivery-stack/ivaas/issues/71)) ([cd04976](https://github.com/benefits-delivery-stack/ivaas/commit/cd04976f8c1ea56ebe1b700736aab5f57ed7dbfa))
* Update base image and package versions ([#26](https://github.com/benefits-delivery-stack/ivaas/issues/26)) ([bd3d821](https://github.com/benefits-delivery-stack/ivaas/commit/bd3d82138988049be89c766fb316d12c2ea8fb08))
* Update python and base image version ([#18](https://github.com/benefits-delivery-stack/ivaas/issues/18)) ([c291924](https://github.com/benefits-delivery-stack/ivaas/commit/c291924d2de08a92819d16b3b2218857f340398a))
* Update uv and specify version-file for uv action ([#19](https://github.com/benefits-delivery-stack/ivaas/issues/19)) ([2708e53](https://github.com/benefits-delivery-stack/ivaas/commit/2708e5391bde57456054373ce8d52ffa9f2e20ff))
* use 1.0.0 for the first release ([#85](https://github.com/benefits-delivery-stack/ivaas/issues/85)) ([e2e2858](https://github.com/benefits-delivery-stack/ivaas/commit/e2e2858b4ea351a36a80c22588f286cebf0c83b3))
