# CHANGELOG


## v2.17.0 (2026-12-28)

### Bug Fixes

- **plan**: Followed Coolify 4.7.11's API changes
  ([`9a658c3`](https://github.com/bauer-group/IP-CoolifyMigration/commit/9a658c345f991c298df3345e4f3c8af72ea92183))

- **quiesce**: Judged kills by the data they held
  ([`69b2b43`](https://github.com/bauer-group/IP-CoolifyMigration/commit/69b2b438afa724174b493a4f64c53de7bedf3afa))

### Continuous Integration

- **labeler**: Switched PR labeler trigger to pull_request
  ([`fbf512e`](https://github.com/bauer-group/IP-CoolifyMigration/commit/fbf512edcee60abe86a57e7f6acc2832f2721d10))

### Documentation

- Update README.MD [automated]
  ([`8af4fd1`](https://github.com/bauer-group/IP-CoolifyMigration/commit/8af4fd12a28f2bd0bfd2b2dc8d86ed158ff24f08))

- **versions**: Recorded the 4.7.13 e2e result
  ([`0a539d4`](https://github.com/bauer-group/IP-CoolifyMigration/commit/0a539d4ee22b817ab5b2dc957d75e7e7862caf92))

### Features

- **versions**: Validated Coolify 4.7.13
  ([`69ad2b9`](https://github.com/bauer-group/IP-CoolifyMigration/commit/69ad2b9a1b355aa0a52c3e98e24028c22a684893))

### Testing

- **e2e**: Waited for the restarted container
  ([`bf28192`](https://github.com/bauer-group/IP-CoolifyMigration/commit/bf28192f24713695cb121ff990f9f5250a8f8c32))


## v2.16.0 (2026-12-08)

### Bug Fixes

- **engine**: Told skipped starts by their message
  ([`a00e833`](https://github.com/bauer-group/IP-CoolifyMigration/commit/a00e8334dd48d96082db1354b2207f97f8f7a282))

- **env**: Carried env values the 4.7.7 way
  ([`d6e1c5f`](https://github.com/bauer-group/IP-CoolifyMigration/commit/d6e1c5fd1758c26537de4855e07b88940ea0d1e9))

- **plan**: Followed Coolify 4.7.7's API changes
  ([`f19b28c`](https://github.com/bauer-group/IP-CoolifyMigration/commit/f19b28c434c271e0e2800077d5582e3799f31edf))

### Documentation

- Update README.MD [automated]
  ([`b29368f`](https://github.com/bauer-group/IP-CoolifyMigration/commit/b29368f3de906900be29406e483bebdaebbdeb9c))

### Features

- **versions**: Validated Coolify 4.7.10
  ([`b2054d9`](https://github.com/bauer-group/IP-CoolifyMigration/commit/b2054d93cd6b98e3908065833e2a8e3aebc6419c))


## v2.15.0 (2026-11-11)

### Bug Fixes

- **binds**: Checked content files on the target
  ([`aa4b9b6`](https://github.com/bauer-group/IP-CoolifyMigration/commit/aa4b9b648d158f47644b75db2d33883564fb8612))

- **binds**: Copied and verified bind mounts
  ([`4700cb9`](https://github.com/bauer-group/IP-CoolifyMigration/commit/4700cb9ab46c1be329b9c81947ad0fe07c37b669))

- **binds**: Hardened the container mount listing
  ([`fec9b21`](https://github.com/bauer-group/IP-CoolifyMigration/commit/fec9b21c8bed092ffb0a72b7aef3751ec29200f1))

- **binds**: Refused symlinked parents at writes
  ([`719a256`](https://github.com/bauer-group/IP-CoolifyMigration/commit/719a25654a78279ebd9e0fb2f30a8e6103a67507))

- **binds**: Skipped a database's TLS certificates
  ([`8bff06f`](https://github.com/bauer-group/IP-CoolifyMigration/commit/8bff06f987a4d26b693b24257e4c39159e0fe6f9))

- **binds**: Vetted bind pairs before COPY writes
  ([`656542a`](https://github.com/bauer-group/IP-CoolifyMigration/commit/656542a4db5dccbf2b1ac5e05c5042d6f0787c93))

- **binds**: Warned about host agents in the plan
  ([`7f133a7`](https://github.com/bauer-group/IP-CoolifyMigration/commit/7f133a748d32908ec52ab146d5b9438946e0e4d9))

- **binds**: Warned about host-wide agents
  ([`c199c37`](https://github.com/bauer-group/IP-CoolifyMigration/commit/c199c37f79ff615d56e9c6a4877ca3958f8497ca))

- **cli**: Promised a source restart only when owed
  ([`25969d8`](https://github.com/bauer-group/IP-CoolifyMigration/commit/25969d8827de35140f15be677077fbd78b98b060))

- **cli**: Restarted what the run never stopped
  ([`59c2370`](https://github.com/bauer-group/IP-CoolifyMigration/commit/59c23707d7330de74616b3b7a4abee0bf81fbaee))

- **containment**: Blocked on failed daemon reads
  ([`1e1159f`](https://github.com/bauer-group/IP-CoolifyMigration/commit/1e1159f6e83b00b30d1887f7ca6b02e559fe6559))

- **engine**: Blocked a revival found after START
  ([`3fa6212`](https://github.com/bauer-group/IP-CoolifyMigration/commit/3fa62121feb513b964fc31b18332b96d454899ea))

- **engine**: Checked the source's deploy history
  ([`cf7909e`](https://github.com/bauer-group/IP-CoolifyMigration/commit/cf7909ec730c154d3fbc6bdbfc06ba491ba059b8))

- **engine**: Checked the stacks stay stopped
  ([`f2214bc`](https://github.com/bauer-group/IP-CoolifyMigration/commit/f2214bc3bebfff99b2d919c214384c46e9b5903f))

- **engine**: Copied tags to targets at finalize
  ([`81f3d7c`](https://github.com/bauer-group/IP-CoolifyMigration/commit/81f3d7cb9c774ed4a42fdb121fdd528c565eb8cc))

- **engine**: Created targets with auto-deploy off
  ([`149aaf7`](https://github.com/bauer-group/IP-CoolifyMigration/commit/149aaf71fed9a11ef797a25c4860484c3e802c40))

- **engine**: Disarmed sources before the capture
  ([`64c3a62`](https://github.com/bauer-group/IP-CoolifyMigration/commit/64c3a6248171a44561f8bbe1ee7e940cb372098e))

- **engine**: Hardened the deploy history witness
  ([`12c6d59`](https://github.com/bauer-group/IP-CoolifyMigration/commit/12c6d593d0accd26a6ce8fff8e780b40c628c1dc))

- **engine**: Ignored read-only volume readers
  ([`0debcac`](https://github.com/bauer-group/IP-CoolifyMigration/commit/0debcaccfb5d9caaf810a37769e858f807183acd))

- **engine**: Journalled source tags at create
  ([`da5157c`](https://github.com/bauer-group/IP-CoolifyMigration/commit/da5157c1ba8627c5ecb3cb98a8042c75a35e9c0e))

- **engine**: Judged revivals from the stop proof
  ([`ce20d2c`](https://github.com/bauer-group/IP-CoolifyMigration/commit/ce20d2c902b37377d0584d1d7361ccebee14a5a9))

- **engine**: Required START's own deployment
  ([`ba3c69f`](https://github.com/bauer-group/IP-CoolifyMigration/commit/ba3c69f3dc9b34bfb18115bb79e8127907386642))

- **finalize**: Checked labels against held hosts
  ([`e806b2e`](https://github.com/bauer-group/IP-CoolifyMigration/commit/e806b2e841f4776012c84290004637f1acd89fb1))

- **finalize**: Flagged sources still routing hosts
  ([`113a1f1`](https://github.com/bauer-group/IP-CoolifyMigration/commit/113a1f1abca1504d3e8da37a500390fcfe713922))

- **plan**: Refused only routers the proxy serves
  ([`b3cc560`](https://github.com/bauer-group/IP-CoolifyMigration/commit/b3cc560f9ee692ea03249c5c32e20bca38e753ea))

- **plan**: Refused resources on another server
  ([`b887564`](https://github.com/bauer-group/IP-CoolifyMigration/commit/b887564143876d46b7f2ccf0e0f48152ed78e18a))

- **plan**: Stated what a revived source does
  ([`88f6eb8`](https://github.com/bauer-group/IP-CoolifyMigration/commit/88f6eb82a3c87d1f8e4a258e0b0591720b1b064c))

- **preflight**: Refused one daemon as two servers
  ([`b8cb49b`](https://github.com/bauer-group/IP-CoolifyMigration/commit/b8cb49bba5190b9c53688dfe10db90e8ef3d121d))

- **quiesce**: Read the deployment record first
  ([`f29d326`](https://github.com/bauer-group/IP-CoolifyMigration/commit/f29d3269eae6ead1a5a3f8ed5d305fadc160f8c6))

- **rollback**: Cancelled deployments before stop
  ([`dd235f2`](https://github.com/bauer-group/IP-CoolifyMigration/commit/dd235f20b2c3f6edc280ce9d61b05625eae06a85))

- **rollback**: Disarmed the targets finalize armed
  ([`5196fad`](https://github.com/bauer-group/IP-CoolifyMigration/commit/5196fad0f84f33fcdf18a534d00fe5f97eefaf56))

- **rollback**: Guarded the source's bind mounts
  ([`43626a5`](https://github.com/bauer-group/IP-CoolifyMigration/commit/43626a546019ea34259b7c48a6f295ee9c7db6b6))

- **rollback**: Journalled each bind removal
  ([`8dc1275`](https://github.com/bauer-group/IP-CoolifyMigration/commit/8dc12752c41baead959ebecece76347209475675))

- **rollback**: Refused volumes recreated empty
  ([`2dd37d1`](https://github.com/bauer-group/IP-CoolifyMigration/commit/2dd37d15f270d3a0d7b235dec462354166c8e4b8))

- **rollback**: Restored deploys once per disarm
  ([`e442040`](https://github.com/bauer-group/IP-CoolifyMigration/commit/e442040d9616934b2f4494d87e4c78d18682202c))

- **rollback**: Took back the tags finalize gave
  ([`5c06ba0`](https://github.com/bauer-group/IP-CoolifyMigration/commit/5c06ba0421535e428c4234cfa6662418cf8ce834))

- **ui**: Stated what a blocked run has touched
  ([`6897f85`](https://github.com/bauer-group/IP-CoolifyMigration/commit/6897f852c11af3ece6de4d5c42b448387b6b119f))

### Documentation

- Documented deploy containment for operators
  ([`238b8f9`](https://github.com/bauer-group/IP-CoolifyMigration/commit/238b8f9538580eef117732314e30b0bf64dce573))

- Update README.MD [automated]
  ([`6135d13`](https://github.com/bauer-group/IP-CoolifyMigration/commit/6135d133f347456c52530209c9cde595ffe62aa6))

- **agents**: Documented deploy containment rules
  ([`6b95693`](https://github.com/bauer-group/IP-CoolifyMigration/commit/6b95693fc92abac2c7d27a4132780e77c9e9c6fa))

- **binds**: Noted two fail-closed limitations
  ([`58706b9`](https://github.com/bauer-group/IP-CoolifyMigration/commit/58706b9103be029eb0ea9552e507e3e342cc83a7))

- **cli**: Described every case of exit code 5
  ([`d9536c8`](https://github.com/bauer-group/IP-CoolifyMigration/commit/d9536c8e36e0c356803b3fb6145a1e32a84a41a3))

- **drift**: Corrected settings and secret notes
  ([`f2e831f`](https://github.com/bauer-group/IP-CoolifyMigration/commit/f2e831f0ac31358ddd9402c117f667b95c4b0158))

- **settings**: Described all deploy_timeout waits
  ([`db1c5ba`](https://github.com/bauer-group/IP-CoolifyMigration/commit/db1c5bad6a8b3fbdfff6d62b026fe322b594ac2e))

### Features

- **engine**: Disarmed source deploys at quiesce
  ([`4b88cd5`](https://github.com/bauer-group/IP-CoolifyMigration/commit/4b88cd5238d27731184d9972cf94863480fe6a9b))

- **plan**: Refused keep for compose routers
  ([`cddaa0e`](https://github.com/bauer-group/IP-CoolifyMigration/commit/cddaa0eba4ca12a780b067c87b4b7833cb7f1b25))

- **plan**: Refused keep with hand-kept labels
  ([`be011ce`](https://github.com/bauer-group/IP-CoolifyMigration/commit/be011ce6e9157ace963aa2ed4a0e014b3ece408e))

- **plan**: Refused same-server migrations
  ([`fcdb9ed`](https://github.com/bauer-group/IP-CoolifyMigration/commit/fcdb9ed5a9f396311ffc4d0873c282182b066fc5))

- **versions**: Validated Coolify 4.7.5
  ([`fb6ae0b`](https://github.com/bauer-group/IP-CoolifyMigration/commit/fb6ae0be49708b787ecc013e6f6652d50807f135))

### Refactoring

- **domain**: Removed requires_source_restart
  ([`32ecb98`](https://github.com/bauer-group/IP-CoolifyMigration/commit/32ecb98258c71ca10ce5989c8b4888a6f3d7cb14))

### Testing

- Aligned finalize tests with target arming
  ([`b304118`](https://github.com/bauer-group/IP-CoolifyMigration/commit/b304118a2941e5e51813d1194e106e9fb5404b98))

- **cli**: Proved run refuses policy-only plans
  ([`7103891`](https://github.com/bauer-group/IP-CoolifyMigration/commit/71038913452517b1de6a5dbee06dd2b89dcc1925))

- **e2e**: Added bind-mount migration test
  ([`53693f9`](https://github.com/bauer-group/IP-CoolifyMigration/commit/53693f941efe35ba6db9b84fc793aa6a20a8ee6b))

- **plan**: Reset logging after the cli tests
  ([`43591dd`](https://github.com/bauer-group/IP-CoolifyMigration/commit/43591dd3f40fac90303808ce182392ea56c909f3))


## v2.14.0 (2026-11-10)

### Bug Fixes

- **engine**: Kept the rename within 255 chars
  ([`ecff0a6`](https://github.com/bauer-group/IP-CoolifyMigration/commit/ecff0a6ace9c32757d59e89330ccbe3105ded167))

- **engine**: Watched start and restart deployments
  ([`c89a6c7`](https://github.com/bauer-group/IP-CoolifyMigration/commit/c89a6c78fc6316cfd967fba6e43c84540496a1d3))

- **envs**: Handled legacy rows written exact
  ([`9e8cca9`](https://github.com/bauer-group/IP-CoolifyMigration/commit/9e8cca9179783f092a56cf799ae36a8a42d87ab4))

- **fidelity**: Narrowed the shared image refusal
  ([`a6b35b7`](https://github.com/bauer-group/IP-CoolifyMigration/commit/a6b35b79e01edeb557365c98b962a0e0aad7f42d))

- **keys**: Took Coolify's authorized_keys lock
  ([`da03d7a`](https://github.com/bauer-group/IP-CoolifyMigration/commit/da03d7a18d9f344e2e668843514404673577b063))

- **plan**: Corrected wording for Coolify 4.7
  ([`fefcdef`](https://github.com/bauer-group/IP-CoolifyMigration/commit/fefcdef1d55e60d16cb478254dd0512d76178c89))

- **services**: Refused dotted names on 4.5-4.6
  ([`bd477fe`](https://github.com/bauer-group/IP-CoolifyMigration/commit/bd477fe4f290f077ff8900a0869b1e851fede55d))

- **services**: Refused leftover parts with tasks
  ([`c879b3f`](https://github.com/bauer-group/IP-CoolifyMigration/commit/c879b3fbce429f891edb09741f1e1d3806232901))

### Chores

- **git**: Ignored saved plan files
  ([`f7e6a28`](https://github.com/bauer-group/IP-CoolifyMigration/commit/f7e6a28adecce11e05a8ffab8a80c2df324771b5))

### Continuous Integration

- **dependabot**: Moved the update schedule to Sunday afternoon
  ([`9db62d2`](https://github.com/bauer-group/IP-CoolifyMigration/commit/9db62d2248217c584398071516981b10cf2c4029))

### Documentation

- Named all token abilities the tool needs
  ([`bb211b3`](https://github.com/bauer-group/IP-CoolifyMigration/commit/bb211b3510c1f6bbf4c32b363025f6a0424c4660))

- Update README.MD [automated]
  ([`fec076e`](https://github.com/bauer-group/IP-CoolifyMigration/commit/fec076e2891d75c42d25cd40d3ce4166542502be))

- **agents**: Corrected the git password note
  ([`bf444bc`](https://github.com/bauer-group/IP-CoolifyMigration/commit/bf444bcf65335d24a6822d8446cf615f6c01e183))

- **security**: Updated the security policy
  ([`463197c`](https://github.com/bauer-group/IP-CoolifyMigration/commit/463197cc042aec71f3ce47e35a58edd6c37c0634))

### Features

- **api**: Carried the 4.7.0 application settings
  ([`cd8a2b6`](https://github.com/bauer-group/IP-CoolifyMigration/commit/cd8a2b6f44a6adba0a3a7a57f9a66b19b09c099a))

- **api**: Warned when Coolify blocks the token
  ([`b4d9085`](https://github.com/bauer-group/IP-CoolifyMigration/commit/b4d9085fc465a3512284e53284506b1a6a4a578d))

- **dns**: Warned of 4.7 records for target hosts
  ([`01d1835`](https://github.com/bauer-group/IP-CoolifyMigration/commit/01d1835abd755d7d6db957c8da8bb83f5c22f566))

- **envs**: Carried empty env values from 4.7
  ([`b403f5f`](https://github.com/bauer-group/IP-CoolifyMigration/commit/b403f5ff86b4e3e805ab2df94be8a4c10904b175))

- **envs**: Warned on server refs, fixed remedies
  ([`7650dcf`](https://github.com/bauer-group/IP-CoolifyMigration/commit/7650dcf98d5b0dcbdedc127990591c438a11be3d))

- **fidelity**: Refused names Coolify 4.7 rejects
  ([`98c37f2`](https://github.com/bauer-group/IP-CoolifyMigration/commit/98c37f272d3c84a250c8a09252168106f270e3c3))

- **plan**: Warned about state no 4.7 API carries
  ([`133b640`](https://github.com/bauer-group/IP-CoolifyMigration/commit/133b64055a253971cd3d6f1948558f703043d667))

- **plan**: Warned about the 4.7 image-scan gate
  ([`2b6c732`](https://github.com/bauer-group/IP-CoolifyMigration/commit/2b6c732a23e0c2815ba4eecdead4132354ce8674))

- **plan**: Warned of missing registry logins
  ([`cfd1b37`](https://github.com/bauer-group/IP-CoolifyMigration/commit/cfd1b3734e4c72eaeb0d0b719fb1bac31877111d))

- **schedules**: Carried use_shell from 4.7.0
  ([`3e131cb`](https://github.com/bauer-group/IP-CoolifyMigration/commit/3e131cb5038c0582e28e9a548e64126375d8cad5))

- **server**: Warned about Coolify's own host key
  ([`1222d8c`](https://github.com/bauer-group/IP-CoolifyMigration/commit/1222d8c8c4822d1de19463fe1f42dabbe5926196))

- **services**: Handled parts removed from compose
  ([`b1a5268`](https://github.com/bauer-group/IP-CoolifyMigration/commit/b1a5268c83f70d83aedade618bab5423720e9e18))

- **services**: Used source compose for templates
  ([`37c5336`](https://github.com/bauer-group/IP-CoolifyMigration/commit/37c5336f0e99eb34b877d1ef4ec4b475165da225))

- **versions**: Validated Coolify 4.7.2
  ([`7c124a3`](https://github.com/bauer-group/IP-CoolifyMigration/commit/7c124a3a4614a6920f85e4ce303cdf01edad26c6))

### Testing

- **e2e**: Fingerprinted mysql with sha2
  ([`a1854ef`](https://github.com/bauer-group/IP-CoolifyMigration/commit/a1854eff101a06dc30476c5e2bda6f6396e9b8e6))

- **e2e**: Validated rig servers with POST
  ([`9085f4f`](https://github.com/bauer-group/IP-CoolifyMigration/commit/9085f4f3a68a46c8e39459d8fba189b2cf6ed600))


## v2.13.0 (2026-11-05)

### Documentation

- Update README.MD [automated]
  ([`af1fb31`](https://github.com/bauer-group/IP-CoolifyMigration/commit/af1fb31a619340f4277f087de9eb858658b41156))

### Features

- **versions**: Validated Coolify 4.6.0
  ([`1d139b7`](https://github.com/bauer-group/IP-CoolifyMigration/commit/1d139b7a88dce5f749a36b311d5e69b1d82f1301))


## v2.12.0 (2026-10-28)

### Bug Fixes

- **envs**: Left compose preview secrets to Coolify
  ([`195c47d`](https://github.com/bauer-group/IP-CoolifyMigration/commit/195c47df1be6e5cbc2866003bb81ae8b9d5c8cd5))

- **envs**: Read a locked Redis password from file
  ([`c3627b7`](https://github.com/bauer-group/IP-CoolifyMigration/commit/c3627b7ee083b739928ba450dff4f83184b6ed87))

- **fidelity**: Refused every regenerated secret
  ([`f5a905d`](https://github.com/bauer-group/IP-CoolifyMigration/commit/f5a905da79fcb62f2715127029a740e7da69603d))

- **fidelity**: Treated redacted compose routing as unknown
  ([`a308ae3`](https://github.com/bauer-group/IP-CoolifyMigration/commit/a308ae3233dc43f8ea838ccb8b96eef5e156b2cf))

### Documentation

- Update README.MD [automated]
  ([`5ae77ec`](https://github.com/bauer-group/IP-CoolifyMigration/commit/5ae77ec5bb24b4c0f66a50114ded9af100c0c297))

### Features

- **api**: Carried the fields Coolify 4.5.1 adds
  ([`2caea9b`](https://github.com/bauer-group/IP-CoolifyMigration/commit/2caea9b5035d2bd39e52c641cd954f9224261803))

- **databases**: Carried settings by PATCH from 4.5.1
  ([`82959b0`](https://github.com/bauer-group/IP-CoolifyMigration/commit/82959b08f7d29e50221638053325aabb79b4f81e))

- **fidelity**: Warned of a Dockerfile health check
  ([`f795cb6`](https://github.com/bauer-group/IP-CoolifyMigration/commit/f795cb660631f6b49a2f7462d16c190745cb8a83))

- **services**: Carried default variables from 4.5.1
  ([`cf09ce6`](https://github.com/bauer-group/IP-CoolifyMigration/commit/cf09ce62b2d3a1c1f255e5cb435f5d9358bbd110))

- **services**: Carried sub-application redirects
  ([`311965c`](https://github.com/bauer-group/IP-CoolifyMigration/commit/311965c1686deff11327b5605776c9c4432f2bde))

- **versions**: Validated Coolify 4.5.1
  ([`93d6a94`](https://github.com/bauer-group/IP-CoolifyMigration/commit/93d6a94bdf6fee3812818c5447cb3bb475eb4ddc))

- **versions**: Validated Coolify 4.5.2
  ([`1aa15c6`](https://github.com/bauer-group/IP-CoolifyMigration/commit/1aa15c67788a8f63c0149689cac0ad01402ce312))

### Refactoring

- **versions**: Added a release registry
  ([`4c1ae1b`](https://github.com/bauer-group/IP-CoolifyMigration/commit/4c1ae1b82e60ecb0cd094db39c7a46121b1cb092))


## v2.11.0 (2026-10-28)

### Documentation

- Update README.MD [automated]
  ([`1cbac2b`](https://github.com/bauer-group/IP-CoolifyMigration/commit/1cbac2bf7c40dfadbdbbcef699c29d38ed41842d))

### Features

- **cli**: Offered to stop offline-only stacks
  ([`b2efb49`](https://github.com/bauer-group/IP-CoolifyMigration/commit/b2efb491bb64cc7f6f5c98c251ae7658bc0f17f6))

### Testing

- **api**: Adjudicated the fields Coolify 4.5.1 adds
  ([`5238f63`](https://github.com/bauer-group/IP-CoolifyMigration/commit/5238f631de7d1b22d4a091326e1fec65b2030cb2))


## v2.10.0 (2026-10-27)

### Bug Fixes

- **api**: Dropped build_pack from image app creates
  ([`a0f04b5`](https://github.com/bauer-group/IP-CoolifyMigration/commit/a0f04b5d11da32f926aa1c408be4441e76cc524a))

- **dns**: Blocked hosts resolving elsewhere
  ([`889f67a`](https://github.com/bauer-group/IP-CoolifyMigration/commit/889f67ab4ca023d04b08854ae298e577fdae2e5a))

- **dns**: Gated services on the hosts they serve
  ([`e2a3ea3`](https://github.com/bauer-group/IP-CoolifyMigration/commit/e2a3ea369f8859ffbf8d66dcc518683d5692744e))

- **engine**: Compensated an interrupted create
  ([`be6acdc`](https://github.com/bauer-group/IP-CoolifyMigration/commit/be6acdc91e819414fbea877d153a63fc0ccd6eb8))

- **engine**: Finished a part-way delete on resume
  ([`70dbb90`](https://github.com/bauer-group/IP-CoolifyMigration/commit/70dbb90e88b5c6f9fc07f7f6b5a5fe24f708c8e7))

- **engine**: Forced claims over deleted targets
  ([`befbd76`](https://github.com/bauer-group/IP-CoolifyMigration/commit/befbd763a3d85252a2b38c7083d28ff2f7c8cae0))

- **engine**: Handed domains over make-before-break
  ([`0375cba`](https://github.com/bauer-group/IP-CoolifyMigration/commit/0375cbaa461249c323a5a1ed45fcb59df4c6ab83))

- **engine**: Hardened locked variable recovery
  ([`5517576`](https://github.com/bauer-group/IP-CoolifyMigration/commit/5517576dffbd1f221148382ecc3c6fbfabb4b60d))

- **engine**: Kept pins until sources hold volumes
  ([`5f53070`](https://github.com/bauer-group/IP-CoolifyMigration/commit/5f5307052ca613676dbd7f55343b2f53273a7143))

- **engine**: Kept the port of legacy service urls
  ([`e0a8b6a`](https://github.com/bauer-group/IP-CoolifyMigration/commit/e0a8b6afc769e754465b4a9f90c0b02e14e7d04d))

- **engine**: Matched carried tasks by uuid
  ([`dbc0fcb`](https://github.com/bauer-group/IP-CoolifyMigration/commit/dbc0fcb96963c61cd9c16baa494e671dc22215ee))

- **engine**: Noted kept pins on a failed restart
  ([`0aa647e`](https://github.com/bauer-group/IP-CoolifyMigration/commit/0aa647edca3b385f399fc966596ae59d48e98f47))

- **engine**: Pinned volumes against docker cleanup
  ([`4681069`](https://github.com/bauer-group/IP-CoolifyMigration/commit/46810695497d07ac406a2392cbfc4dbd40967058))

- **engine**: Re-read targets before the release
  ([`977d7dd`](https://github.com/bauer-group/IP-CoolifyMigration/commit/977d7ddc289bbbd977fe9f84fad7c1bb7421cd15))

- **engine**: Refused rollback over a lost source
  ([`2f54a7b`](https://github.com/bauer-group/IP-CoolifyMigration/commit/2f54a7b33c1c22a2dd585dc044b022012b32408e))

- **engine**: Refused rollback past delete finalize
  ([`416f177`](https://github.com/bauer-group/IP-CoolifyMigration/commit/416f177a43cf70ab5e9ad0b81c08ad554d1a9ef1))

- **engine**: Rehydrated volume pairs on resume
  ([`43fc522`](https://github.com/bauer-group/IP-CoolifyMigration/commit/43fc5226037aaa2185577a8f7e3d2bf09ce93125))

- **engine**: Restarted each source once per stop
  ([`fb64129`](https://github.com/bauer-group/IP-CoolifyMigration/commit/fb6412997ca143ad75262a5cc05401333806ba11))

- **engine**: Restarted source after failed quiesce
  ([`23ccf9b`](https://github.com/bauer-group/IP-CoolifyMigration/commit/23ccf9b88244a06a2c120f71d2fe6fadda06c5af))

- **engine**: Restored domains before the restart
  ([`331bb6e`](https://github.com/bauer-group/IP-CoolifyMigration/commit/331bb6e28e73e51c281dd111fbc6c4dac1e38346))

- **engine**: Scoped route keys to their images
  ([`df2a1cc`](https://github.com/bauer-group/IP-CoolifyMigration/commit/df2a1ccbbe9008395738dd03bfa199c65bf12a8d))

- **fidelity**: Checked compose ports from 4.3.15
  ([`dbb8c78`](https://github.com/bauer-group/IP-CoolifyMigration/commit/dbb8c788227df089879d1c8e46fb14f46664d317))

- **fidelity**: Refused multi-server applications
  ([`ab91bc5`](https://github.com/bauer-group/IP-CoolifyMigration/commit/ab91bc57524682822a5525d96c4eb486f70cf39d))

- **fidelity**: Warned when database TLS is lost
  ([`6ae5efa`](https://github.com/bauer-group/IP-CoolifyMigration/commit/6ae5efa139fc89d2f35313a4a5c7ed02d91d2f70))

- **observability**: Hid frame locals in crash logs
  ([`3375068`](https://github.com/bauer-group/IP-CoolifyMigration/commit/3375068fd4f9e13d2200d07add0e40b382a9bd62))

### Documentation

- Update README.MD [automated]
  ([`d38e369`](https://github.com/bauer-group/IP-CoolifyMigration/commit/d38e36938d6164918a09fba1abbf016aae1bc08e))

- **safety**: Described when volume pins go
  ([`aa536c7`](https://github.com/bauer-group/IP-CoolifyMigration/commit/aa536c731d0fdd04aa41e0df10f1818b9fb4cece))

### Features

- **cli**: Added unpin for pins a rollback kept
  ([`acd44cd`](https://github.com/bauer-group/IP-CoolifyMigration/commit/acd44cd496cda9f6ee1f47ef7876368b317e6c28))

- **engine**: Carried database backup schedules
  ([`92c2df5`](https://github.com/bauer-group/IP-CoolifyMigration/commit/92c2df52e73a40ecbd0462241ff5b06d3ce93841))

- **engine**: Carried scheduled tasks to target
  ([`05c0b10`](https://github.com/bauer-group/IP-CoolifyMigration/commit/05c0b10dc0456faebff787f65cec9828e64b7f25))

- **engine**: Carried service domains to targets
  ([`3d24339`](https://github.com/bauer-group/IP-CoolifyMigration/commit/3d24339a6cc7fd8a21699929db293bb19a10ce01))

- **engine**: Recovered locked variables
  ([`af3640c`](https://github.com/bauer-group/IP-CoolifyMigration/commit/af3640c0a46520f8c041616da7bcdd8b04c98ff1))

- **plan**: Noted unreadable volume backups
  ([`259de27`](https://github.com/bauer-group/IP-CoolifyMigration/commit/259de27922822a43d5f93d238ae0716605129d69))

- **plan**: Refused parked hosts and hidden ports
  ([`69e85eb`](https://github.com/bauer-group/IP-CoolifyMigration/commit/69e85eb3dd94cbfb1628be32620d6cdb78ec96a4))

- **plan**: Refused unusable service urls
  ([`b6fc8e9`](https://github.com/bauer-group/IP-CoolifyMigration/commit/b6fc8e9546877b9d28d49f24843c73fc76c720c6))

- **plan**: Warned of cloudflare-hosted domains
  ([`82426e4`](https://github.com/bauer-group/IP-CoolifyMigration/commit/82426e4add784e9ae3d8d6964529cfbe63f2e580))

- **plan**: Warned of servers that prune volumes
  ([`454aacc`](https://github.com/bauer-group/IP-CoolifyMigration/commit/454aacce3ef981e264a0b134cc53c0d44810acee))

### Testing

- **e2e**: Covered locked variable recovery
  ([`0286035`](https://github.com/bauer-group/IP-CoolifyMigration/commit/028603558f5612e2fe0aebb18613b4526bc6bbbd))

- **e2e**: Covered the domain hand-over
  ([`3e0596b`](https://github.com/bauer-group/IP-CoolifyMigration/commit/3e0596ba5822703b873c53f2709554273c7985e7))

- **e2e**: Retried psql while postgres restarts
  ([`2037114`](https://github.com/bauer-group/IP-CoolifyMigration/commit/20371144302c11cdcc44d44e740963ad8bf376a5))

- **e2e**: Retried seeds while engines initialise
  ([`480a66d`](https://github.com/bauer-group/IP-CoolifyMigration/commit/480a66da715813133e7cd9e0853f6b51e891d004))


## v2.9.0 (2026-10-26)

### Bug Fixes

- **api**: Aligned create requests with Coolify 4.5
  ([`c1086ac`](https://github.com/bauer-group/IP-CoolifyMigration/commit/c1086ac1d0bc708dfecf889e6a044dda99b7039d))

- **api**: Corrected the 403 hints and token docs
  ([`a150525`](https://github.com/bauer-group/IP-CoolifyMigration/commit/a150525277d78df5293ec19ddafd5129b253fc40))

- **cli**: Extended the validated range to 4.5.0
  ([`b65f22d`](https://github.com/bauer-group/IP-CoolifyMigration/commit/b65f22d7df1849a402c0c6acbd29134e88957c74))

- **engine**: Rehearsed service pairing pre-stop
  ([`463ba53`](https://github.com/bauer-group/IP-CoolifyMigration/commit/463ba53fdd2e08f6e0acfc3b1e778874cca256c0))

### Chores

- **ci**: Updated actions/setup-python to v7
  ([#4](https://github.com/bauer-group/IP-CoolifyMigration/pull/4),
  [`43d8b6b`](https://github.com/bauer-group/IP-CoolifyMigration/commit/43d8b6b35884867a70e6ed2486dd4e5e5c1284fd))

### Documentation

- Update README.MD [automated]
  ([`6db64ff`](https://github.com/bauer-group/IP-CoolifyMigration/commit/6db64ffcb7a7b3cc03e8ce4a0c420025897f046b))

- **agents**: Recorded the Coolify 4.5.0 audit
  ([`70b057c`](https://github.com/bauer-group/IP-CoolifyMigration/commit/70b057c7f9864423e2b80f2b4bc9ea8d35288a0d))

### Features

- **plan**: Refused what the API cannot recreate
  ([`b788a8c`](https://github.com/bauer-group/IP-CoolifyMigration/commit/b788a8c1f780069949ac4284e70065d5e7133597))

### Testing

- **e2e**: Made the rig run against Coolify 4.5
  ([`ff5cb78`](https://github.com/bauer-group/IP-CoolifyMigration/commit/ff5cb7870da8fd4758b19752186ed4ed7ef6f456))


## v2.8.4 (2026-10-21)

### Bug Fixes

- **plan**: Warned on dropped app naming settings
  ([`dcf9add`](https://github.com/bauer-group/IP-CoolifyMigration/commit/dcf9addeefb731aebd258502a837490cf0801e6c))

### Chores

- **ci**: Removed issue AI summary workflow
  ([`fdfba14`](https://github.com/bauer-group/IP-CoolifyMigration/commit/fdfba1477fb4349e0d6387527c4a21ab518d50dd))

### Continuous Integration

- **security**: Disabled Gitleaks scanning
  ([`d338747`](https://github.com/bauer-group/IP-CoolifyMigration/commit/d338747ddcc11fc6d1fb54bf7530018d81ff6edf))

### Documentation

- Update README.MD [automated]
  ([`aad5f1d`](https://github.com/bauer-group/IP-CoolifyMigration/commit/aad5f1dd2ba71cc63a85f7e27d0abbd30caea023))

- **security**: Regenerated policy for 2.8.x
  ([`63a45dc`](https://github.com/bauer-group/IP-CoolifyMigration/commit/63a45dc1c69f34f34b7c80f770f023e1f9643024))

### Testing

- **api**: Triaged the container name prefix field
  ([`6218ca9`](https://github.com/bauer-group/IP-CoolifyMigration/commit/6218ca9530d11f86b2e6e998284b20486179d524))


## v2.8.3 (2026-08-26)

### Documentation

- Update README.MD [automated]
  ([`85b201b`](https://github.com/bauer-group/IP-CoolifyMigration/commit/85b201bbfebdcd7a62e5179b1452b1f0a8780333))


## v2.8.2 (2026-08-26)

### Bug Fixes

- **engine**: Fixed health gate on exited containers
  ([`100f427`](https://github.com/bauer-group/IP-CoolifyMigration/commit/100f427bb8933582b8e7ee933930d490e9871813))

- **quiesce**: Scoped refusals to the data at risk
  ([`1bb615b`](https://github.com/bauer-group/IP-CoolifyMigration/commit/1bb615bb94032b1865551d3f5e9a48689a351972))

### Documentation

- Update README.MD [automated]
  ([`1e5704c`](https://github.com/bauer-group/IP-CoolifyMigration/commit/1e5704cf4aca3bfa838d05c07be13cd3d7b00e50))


## v2.8.1 (2026-08-26)

### Bug Fixes

- **cli**: Extended the validated range to Coolify 4.3.10
  ([`ee60bde`](https://github.com/bauer-group/IP-CoolifyMigration/commit/ee60bdef7cf4e5015e17eed1bffb7fc01aaa926b))

- **preflight**: Caught stale Coolify name labels
  ([`019f029`](https://github.com/bauer-group/IP-CoolifyMigration/commit/019f029a57a8538ac704af08caf5b350f891e167))

- **transfer**: Fixed #-named entries being skipped
  ([`d0853ef`](https://github.com/bauer-group/IP-CoolifyMigration/commit/d0853ef8ec712dff8d2c0a9dfbef8ed3d1e25ae2))

- **ui**: Sorted every list the operator picks from
  ([`46d7e21`](https://github.com/bauer-group/IP-CoolifyMigration/commit/46d7e21d18ef8d27c3e65f25c1d5b6faf286159d))

### Documentation

- Update README.MD [automated]
  ([`689ec89`](https://github.com/bauer-group/IP-CoolifyMigration/commit/689ec89cc86eb3eb82e94aa299450e296e93ed83))


## v2.8.0 (2026-08-16)

### Documentation

- Update README.MD [automated]
  ([`e8a1ce0`](https://github.com/bauer-group/IP-CoolifyMigration/commit/e8a1ce0ef1900d8fa8d82927d64fd99c4374d585))

### Features

- **api**: Aligned the API contract with Coolify 4.3
  ([`b1e87aa`](https://github.com/bauer-group/IP-CoolifyMigration/commit/b1e87aa6eeeefabe68ea2cfcbe541d1d619cc7e4))


## v2.7.7 (2026-07-23)

### Bug Fixes

- **rollback**: Forced the source domain restore past the parking 409
  ([`a87cef1`](https://github.com/bauer-group/IP-CoolifyMigration/commit/a87cef1dd6a6b4b174a5ea9241bfe10985538902))

- **transfer**: Carried the volume root's ownership across a split copy
  ([`c0fbb30`](https://github.com/bauer-group/IP-CoolifyMigration/commit/c0fbb3024af3fc4a82e3914279ea8a6c46fdbd6b))

### Documentation

- Update README.MD [automated]
  ([`f6b356e`](https://github.com/bauer-group/IP-CoolifyMigration/commit/f6b356e1d01a0077a490b9dcc1a9617204f6dc15))


## v2.7.6 (2026-07-22)

### Bug Fixes

- **engine**: Paired compose volumes by volume key
  ([`aaa864a`](https://github.com/bauer-group/IP-CoolifyMigration/commit/aaa864adf9ea2caa32f3d233558ba571bde52f56))

### Documentation

- Update README.MD [automated]
  ([`d8b7f12`](https://github.com/bauer-group/IP-CoolifyMigration/commit/d8b7f1271a83cb332900c611712733f195a6abb5))


## v2.7.5 (2026-07-22)

### Chores

- Scrubbed project names from comments and tests
  ([`b31f9c4`](https://github.com/bauer-group/IP-CoolifyMigration/commit/b31f9c41d150dd992f44f921fe7753850e094de9))

### Documentation

- Update README.MD [automated]
  ([`f10248a`](https://github.com/bauer-group/IP-CoolifyMigration/commit/f10248af6e824ae7062eef683f148545a2785d76))


## v2.7.4 (2026-07-22)

### Bug Fixes

- **plan**: Resolved git auth from source columns, not create fields
  ([`d40912e`](https://github.com/bauer-group/IP-CoolifyMigration/commit/d40912eb13dd08815a4bf851bb1e066cf9ddbae1))

- **preflight**: Diagnosed private repos behind public sources
  ([`53c6eee`](https://github.com/bauer-group/IP-CoolifyMigration/commit/53c6eeed08ada2258fe39a690ecde5b45b6ce1cf))

### Documentation

- Update README.MD [automated]
  ([`733f24d`](https://github.com/bauer-group/IP-CoolifyMigration/commit/733f24d90fd9a5d5bb83e0050012da911aed6f25))


## v2.7.3 (2026-07-22)

### Bug Fixes

- **create**: Gated compose targets before the stop
  ([`db2a2eb`](https://github.com/bauer-group/IP-CoolifyMigration/commit/db2a2eb7906c34600d2b97a50c5e074d4677bdb1))

- **discover**: Fixed git-compose migration failure
  ([`d546963`](https://github.com/bauer-group/IP-CoolifyMigration/commit/d546963e680445590db9fd09233e7aef621449ef))

### Documentation

- Update README.MD [automated]
  ([`a74ce7f`](https://github.com/bauer-group/IP-CoolifyMigration/commit/a74ce7fc8867edd7e841762fefbfffc0cff3e03c))


## v2.7.2 (2026-07-21)

### Bug Fixes

- **discover**: Paired a volume shared by two containers
  ([`305f5eb`](https://github.com/bauer-group/IP-CoolifyMigration/commit/305f5eb88f185a2218437696b4360da2c0af447e))

### Documentation

- Update README.MD [automated]
  ([`b9a5955`](https://github.com/bauer-group/IP-CoolifyMigration/commit/b9a5955c5e38ce387799ae4b3afe4128bd703d3f))


## v2.7.1 (2026-07-21)

### Bug Fixes

- **quiesce**: Tolerated a container removed mid-stop
  ([`1787b6c`](https://github.com/bauer-group/IP-CoolifyMigration/commit/1787b6caa6bd4a9eeb199eb86c46f7684696ae62))

### Documentation

- Update README.MD [automated]
  ([`4d9a130`](https://github.com/bauer-group/IP-CoolifyMigration/commit/4d9a13049e6f3974f0a5a2bb8ce8656d0b951d32))

### Testing

- **api**: Adjudicated the v4.2.0 tags drift
  ([`b9e4bf7`](https://github.com/bauer-group/IP-CoolifyMigration/commit/b9e4bf7d2e2ba3f68b10ea6dab8ae4d6f889ce44))


## v2.7.0 (2026-07-21)

### Bug Fixes

- **transfer**: Probed reachability with bash, not dash
  ([`14a5252`](https://github.com/bauer-group/IP-CoolifyMigration/commit/14a52522867bc51377333d14fbd9f572212d2a83))

### Chores

- **ci**: Removed redundant teams notification
  ([`43b8cf4`](https://github.com/bauer-group/IP-CoolifyMigration/commit/43b8cf46db4090f79c7f071b37c6302ec0b465a8))

### Documentation

- Update README.MD [automated]
  ([`01ced27`](https://github.com/bauer-group/IP-CoolifyMigration/commit/01ced27e2945eb6d3821f46028bd265b276a11b3))

### Features

- **engine**: Checked the transfer endpoint before quiesce
  ([`6f69b77`](https://github.com/bauer-group/IP-CoolifyMigration/commit/6f69b77b415938c94173553fa4cf0ca958d03e7e))


## v2.6.1 (2026-07-21)

### Documentation

- Update README.MD [automated]
  ([`122bde9`](https://github.com/bauer-group/IP-CoolifyMigration/commit/122bde9722aa4ffecd0ba2fd52f4e3c76a2071d9))


## v2.6.0 (2026-07-21)

### Bug Fixes

- **api**: Reverted the main-only tag transfer
  ([`8420d63`](https://github.com/bauer-group/IP-CoolifyMigration/commit/8420d635a6301908851432e539b0f4c6f8c3d87e))

- **transfer**: Dialled the tunnel by address, not by name
  ([`40e0815`](https://github.com/bauer-group/IP-CoolifyMigration/commit/40e0815cd1060d983a2181fd2a118cd0610c1a2c))

### Continuous Integration

- **labeler**: Added the config actions/labeler requires
  ([`e3a3339`](https://github.com/bauer-group/IP-CoolifyMigration/commit/e3a3339fe8e6744be3c46f3c5bc9cd2a6df75c88))

### Documentation

- Update README.MD [automated]
  ([`5367c68`](https://github.com/bauer-group/IP-CoolifyMigration/commit/5367c68de3c02cac6d795da95026b81ba7895c27))

- **api**: Recorded the adjudicated application settings gap
  ([`ea32d97`](https://github.com/bauer-group/IP-CoolifyMigration/commit/ea32d97916fb3f47042be524ed49515f860c2bdd))

- **api**: Recorded the settings gap as an accepted outcome
  ([`6924df5`](https://github.com/bauer-group/IP-CoolifyMigration/commit/6924df5ff4f9c347c5a471c2e91584d9d2470929))

### Features

- **engine**: Recorded the Coolify version in preflight
  ([`90de042`](https://github.com/bauer-group/IP-CoolifyMigration/commit/90de042f34f6f0a9dcd2ab48e49cd69070c942fe))

### Testing

- **api**: Pinned the drift canary to the newest release
  ([`92e50ca`](https://github.com/bauer-group/IP-CoolifyMigration/commit/92e50caf4bbe870088a15439566350202d2337b9))


## v2.5.6 (2026-07-20)

### Bug Fixes

- **api**: Carried resource tags across the migration
  ([`88a9961`](https://github.com/bauer-group/IP-CoolifyMigration/commit/88a9961ac89b879197423f0c9b24081f83690e63))

### Continuous Integration

- **security**: Granted scopes the scan module requires
  ([`aa963e3`](https://github.com/bauer-group/IP-CoolifyMigration/commit/aa963e33c5e154a435ce360934558f6c7b56dd5d))

- **workflows**: Granted scopes the called modules require
  ([`a63ca77`](https://github.com/bauer-group/IP-CoolifyMigration/commit/a63ca772d90e7705a0f30f49f669c549db06d68c))

### Documentation

- Update README.MD [automated]
  ([`88700c3`](https://github.com/bauer-group/IP-CoolifyMigration/commit/88700c387802ffc60a36acb21f584c782a667fde))


## v2.5.5 (2026-07-16)

### Bug Fixes

- **api**: Kept a domain-less stack domain-less
  ([`ab097d2`](https://github.com/bauer-group/IP-CoolifyMigration/commit/ab097d2a23f17d561e7c4a2aea3eba5753678ff7))

### Documentation

- Update README.MD [automated]
  ([`5ae15ab`](https://github.com/bauer-group/IP-CoolifyMigration/commit/5ae15ab14c4dacadab59df5e9b12b1d7ee5a8354))


## v2.5.4 (2026-07-16)

### Bug Fixes

- **engine**: Rollback restores the source's original URL
  ([`274a990`](https://github.com/bauer-group/IP-CoolifyMigration/commit/274a99082f3d89230ba038bf85a169ede4f383a7))

### Documentation

- Update README.MD [automated]
  ([`d71b692`](https://github.com/bauer-group/IP-CoolifyMigration/commit/d71b6921e421b72436054fa9acb16fcbfc63b011))


## v2.5.3 (2026-07-16)

### Bug Fixes

- **engine**: DNS gate reads the target and resolves server IPs
  ([`5aadf28`](https://github.com/bauer-group/IP-CoolifyMigration/commit/5aadf2899acd1f89dbeb459c33c8d0d28c3a5568))

### Documentation

- Update README.MD [automated]
  ([`056a960`](https://github.com/bauer-group/IP-CoolifyMigration/commit/056a96084cf279d8c6c2051a8e95b365849ab3db))


## v2.5.2 (2026-07-16)

### Bug Fixes

- **engine**: Freed source custom domains before create (409)
  ([`9ab11c6`](https://github.com/bauer-group/IP-CoolifyMigration/commit/9ab11c634989020fdabb9f5b8c3a852acc7fa500))

### Documentation

- Update README.MD [automated]
  ([`e726fd0`](https://github.com/bauer-group/IP-CoolifyMigration/commit/e726fd0ed80f49f2c05783216d0b983993349784))


## v2.5.1 (2026-07-16)

### Bug Fixes

- **engine**: Waited for target compose volumes before pairing
  ([`903291f`](https://github.com/bauer-group/IP-CoolifyMigration/commit/903291fa7fd170c481195f86e92d25d54e0aeb67))

### Documentation

- Update README.MD [automated]
  ([`3fe65a1`](https://github.com/bauer-group/IP-CoolifyMigration/commit/3fe65a159b8fd773d74f5662b2f3dcfeaaab3750))


## v2.5.0 (2026-07-16)

### Bug Fixes

- **planner**: Discovered volumes by project name, not uuid
  ([`99163cf`](https://github.com/bauer-group/IP-CoolifyMigration/commit/99163cffef467dd7f885d192554926949d448c70))

### Documentation

- Update README.MD [automated]
  ([`d599482`](https://github.com/bauer-group/IP-CoolifyMigration/commit/d5994820db34ea5911167583d832b240de7451b8))

### Features

- **doctor**: Warned when the Coolify version is untested
  ([`e5016a8`](https://github.com/bauer-group/IP-CoolifyMigration/commit/e5016a88cf0eb84c8a42f29afa0e6cf694329d67))


## v2.4.2 (2026-07-16)

### Bug Fixes

- **api**: Remapped compose per-service domains
  ([`a21513e`](https://github.com/bauer-group/IP-CoolifyMigration/commit/a21513ebbe6ec55a197e17ed86aa7bf5b43aaeb3))

### Documentation

- Update README.MD [automated]
  ([`1a16985`](https://github.com/bauer-group/IP-CoolifyMigration/commit/1a16985c148da330e032f95252761e55f41d0965))


## v2.4.1 (2026-07-16)

### Bug Fixes

- **api**: Base64-encoded custom_labels on app create
  ([`ac757a8`](https://github.com/bauer-group/IP-CoolifyMigration/commit/ac757a8aac92b7280816b9c8878c902fd2a22745))

### Documentation

- Update README.MD [automated]
  ([`8ebe128`](https://github.com/bauer-group/IP-CoolifyMigration/commit/8ebe12843d4f98bc362908f8f42456caf6ac181e))


## v2.4.0 (2026-07-16)

### Documentation

- Update README.MD [automated]
  ([`f649bb1`](https://github.com/bauer-group/IP-CoolifyMigration/commit/f649bb139cb57fac631eeecb0063c5c9f592110d))

### Features

- **dns**: Added --source/--target-wildcard overrides
  ([`24eda7c`](https://github.com/bauer-group/IP-CoolifyMigration/commit/24eda7c476264d6232afaea5be154b395d7a1d66))


## v2.3.0 (2026-07-16)

### Documentation

- Update README.MD [automated]
  ([`0d3cfd7`](https://github.com/bauer-group/IP-CoolifyMigration/commit/0d3cfd74c76319b02592b891b281ae8ffee10a4f))

### Features

- **dns**: Rewrote server-bound URLs onto target
  ([`3add035`](https://github.com/bauer-group/IP-CoolifyMigration/commit/3add035edf95eb47a6a3c7495d7797b6a069cfba))


## v2.2.3 (2026-07-16)

### Bug Fixes

- **engine**: Finish the no-volume migration path
  ([`0c1a4b8`](https://github.com/bauer-group/IP-CoolifyMigration/commit/0c1a4b8684f6f872d01d72c1d0236e1be04ea63a))

### Documentation

- Update README.MD [automated]
  ([`764b31e`](https://github.com/bauer-group/IP-CoolifyMigration/commit/764b31e4b7d1dd73076634154bf97f5f5524131a))


## v2.2.2 (2026-07-16)

### Bug Fixes

- **engine**: Do not abort quiesce on a resource with no volumes
  ([`03e580e`](https://github.com/bauer-group/IP-CoolifyMigration/commit/03e580e0bee3eb0d6d831c57063b4e1bb742b265))

### Documentation

- Update README.MD [automated]
  ([`3a298d5`](https://github.com/bauer-group/IP-CoolifyMigration/commit/3a298d5fa2cc1e388e486f87455c27ae883000fe))


## v2.2.1 (2026-07-16)

### Bug Fixes

- **api**: Rebuild the git URL when recreating a public app
  ([`467c53d`](https://github.com/bauer-group/IP-CoolifyMigration/commit/467c53d4c13ca5e49693ac507fed051f868bc6e2))

### Documentation

- Update README.MD [automated]
  ([`a41bdca`](https://github.com/bauer-group/IP-CoolifyMigration/commit/a41bdca77c9a13912c9acf750a51c494802ac6bb))


## v2.2.0 (2026-07-16)

### Documentation

- Update README.MD [automated]
  ([`fcc64c1`](https://github.com/bauer-group/IP-CoolifyMigration/commit/fcc64c17e9bfc7ff93845fb9493514369fc86a94))

### Features

- Doctor server checks and rsync auto-install
  ([`1e226cd`](https://github.com/bauer-group/IP-CoolifyMigration/commit/1e226cda3afcb7cee8783aff195238f68c45505b))


## v2.1.5 (2026-07-16)

### Bug Fixes

- **ssh**: Record port-22 host keys under the bare hostname
  ([`e108e3a`](https://github.com/bauer-group/IP-CoolifyMigration/commit/e108e3a7de94295a9a0710214172204513915877))

### Documentation

- Update README.MD [automated]
  ([`80ee94d`](https://github.com/bauer-group/IP-CoolifyMigration/commit/80ee94d0a8f66bb41b7fe387aab4f1d3e6651908))


## v2.1.4 (2026-07-16)

### Bug Fixes

- **ssh**: Require a known_hosts path to trust a host key
  ([`9c9eb35`](https://github.com/bauer-group/IP-CoolifyMigration/commit/9c9eb35de891ca85ead2f774e8156dc3eb9eae59))

### Documentation

- Update README.MD [automated]
  ([`9be2595`](https://github.com/bauer-group/IP-CoolifyMigration/commit/9be259542136aa7696a82084352ced6738553c9c))


## v2.1.3 (2026-07-16)

### Bug Fixes

- **ssh**: Restore accept-any when trusting without a known_hosts file
  ([`2ac49c8`](https://github.com/bauer-group/IP-CoolifyMigration/commit/2ac49c83a9579f06e55fdf1c85a2046c8a2e4a63))

### Documentation

- Update README.MD [automated]
  ([`0fbb124`](https://github.com/bauer-group/IP-CoolifyMigration/commit/0fbb124de8a10120cc0039daa584c9b4989d8150))


## v2.1.2 (2026-07-16)

### Bug Fixes

- **ssh**: Interactive host-key prompt and working TOFU
  ([`526ab0b`](https://github.com/bauer-group/IP-CoolifyMigration/commit/526ab0b28123404b9aef4675a35fefcd270982b8))

### Documentation

- Update README.MD [automated]
  ([`dc49e07`](https://github.com/bauer-group/IP-CoolifyMigration/commit/dc49e07203d13f347cb83490e911612400f237df))


## v2.1.1 (2026-07-16)

### Bug Fixes

- **cli**: Bare resource uuid and swallowed errors
  ([`71d5a1b`](https://github.com/bauer-group/IP-CoolifyMigration/commit/71d5a1b0270c596f68ff2bce62bc71579eb242f3))

### Documentation

- Update README.MD [automated]
  ([`79539fe`](https://github.com/bauer-group/IP-CoolifyMigration/commit/79539fea9690192e20ff4790fb5152534046e7b9))

### Testing

- **cli**: Covered uuid-based selection
  ([`aa28700`](https://github.com/bauer-group/IP-CoolifyMigration/commit/aa28700f8a29e084342cd1e9fe27663086677b72))


## v2.1.0 (2026-07-16)

### Documentation

- Update README.MD [automated]
  ([`cc85672`](https://github.com/bauer-group/IP-CoolifyMigration/commit/cc856725421eaa9d88dde5f4740a194c3a53939a))

### Features

- **cli**: Recursive listing, fixed prompt crash
  ([`a3bb1c4`](https://github.com/bauer-group/IP-CoolifyMigration/commit/a3bb1c44535fda27b569e77e67a31948a1418cd8))


## v2.0.0 (2026-07-16)

### Documentation

- Update README.MD [automated]
  ([`6a944c5`](https://github.com/bauer-group/IP-CoolifyMigration/commit/6a944c5fe605e666f2ee0afca838d353f1104279))

- **quickstart**: Added venv lifecycle guide
  ([`767dbe9`](https://github.com/bauer-group/IP-CoolifyMigration/commit/767dbe9a1678f40c45b5b6be51096588f1b10711))

### Features

- **cli**: Added scoped migration and discovery
  ([`50b55e8`](https://github.com/bauer-group/IP-CoolifyMigration/commit/50b55e8fe90b39ed21d72c15b64665934865dd58))

### Testing

- **cli**: Covered picker, selection and confirm
  ([`eb3fac8`](https://github.com/bauer-group/IP-CoolifyMigration/commit/eb3fac8555a3565ef12649c7fec606855b8e8e41))

### Breaking Changes

- **cli**: `plan`/`run <project>` now migrate the whole project (every environment). They previously
  defaulted to the `production` environment; use `<project>/production` or `--environment
  production` for the old behaviour.


## v1.0.2 (2026-07-16)

### Bug Fixes

- **gitattributes**: Add comment for generated text files
  ([`41ef22f`](https://github.com/bauer-group/IP-CoolifyMigration/commit/41ef22f7ae72f71df2a0a18fec32f3726c26390d))

### Build System

- Fixed changelog generation for PSR 10
  ([`c2a7689`](https://github.com/bauer-group/IP-CoolifyMigration/commit/c2a7689bcccf92b100c58e5b2058b99dc962b59d))

### Chores

- **ci**: Bump actions/cache from 5 to 6
  ([#2](https://github.com/bauer-group/IP-CoolifyMigration/pull/2),
  [`89290f2`](https://github.com/bauer-group/IP-CoolifyMigration/commit/89290f2f13da2f3bb4f3f45da6bc5bbf952b715a))

- **ci**: Bump actions/checkout from 6 to 7
  ([#1](https://github.com/bauer-group/IP-CoolifyMigration/pull/1),
  [`7ef96be`](https://github.com/bauer-group/IP-CoolifyMigration/commit/7ef96be9323b0b547c99cdbb22e11bf0dc1bf03b))

- **deps**: Update structlog requirement
  ([#3](https://github.com/bauer-group/IP-CoolifyMigration/pull/3),
  [`453d7c6`](https://github.com/bauer-group/IP-CoolifyMigration/commit/453d7c6dd4af698b3829dc4a41aebaa6b055df79))

- **deps**: Update structlog requirement from <26.0.0,>=24.4.0 to >=24.4.0,<27.0.0
  ([#3](https://github.com/bauer-group/IP-CoolifyMigration/pull/3),
  [`453d7c6`](https://github.com/bauer-group/IP-CoolifyMigration/commit/453d7c6dd4af698b3829dc4a41aebaa6b055df79))

### Continuous Integration

- Added a release-asset upload workflow
  ([`78f051e`](https://github.com/bauer-group/IP-CoolifyMigration/commit/78f051e1f51d01b53623f45d7a10160896372e0a))

- Disabled the org SECURITY.MD generator
  ([`bb97119`](https://github.com/bauer-group/IP-CoolifyMigration/commit/bb97119604bf7cefcaf39800a6a1add638c02b89))

- Fixed the security-scan workflow caller
  ([`1668417`](https://github.com/bauer-group/IP-CoolifyMigration/commit/16684177c59983304c75cd757cd8204c5eb6eee3))

- Removed the conflicting doc-check gate
  ([`94427e3`](https://github.com/bauer-group/IP-CoolifyMigration/commit/94427e37bf703572e7fa04710bb4e0e0c5b62cd9))

### Documentation

- Corrected the supported version to 1.0.x
  ([`b8f51a8`](https://github.com/bauer-group/IP-CoolifyMigration/commit/b8f51a80a8b699860604468825acc3f6e5a4a597))

- Update README.MD [automated]
  ([`95331f6`](https://github.com/bauer-group/IP-CoolifyMigration/commit/95331f636d40472725d4b457b9c2b85da321bc65))

- Update vulnerability reporting instructions in SECURITY.template.MD
  ([`bcdf8d1`](https://github.com/bauer-group/IP-CoolifyMigration/commit/bcdf8d114d4d7880a69b856fcbbbff7d39215314))

### Testing

- Synced the e2e runner to structlog <27
  ([#3](https://github.com/bauer-group/IP-CoolifyMigration/pull/3),
  [`453d7c6`](https://github.com/bauer-group/IP-CoolifyMigration/commit/453d7c6dd4af698b3829dc4a41aebaa6b055df79))


## v1.0.1 (2026-07-16)

### Bug Fixes

- **ci**: Fixed the integration rig on Linux CI
  ([`e38c9cd`](https://github.com/bauer-group/IP-CoolifyMigration/commit/e38c9cd100c79228922cf586abe37c239ccdf9ad))

### Documentation

- Update README.MD [automated]
  ([`ff78917`](https://github.com/bauer-group/IP-CoolifyMigration/commit/ff78917b42f6ec4de875eaf6316892cefccebb85))


## v1.0.0 (2026-07-16)

### Bug Fixes

- **core**: Aligned the tool with a real Coolify
  ([`3892288`](https://github.com/bauer-group/IP-CoolifyMigration/commit/389228843331e6377efcecceb109b2b96ba50206))

- **f2**: Defaulted an empty server user to root
  ([`682a3d4`](https://github.com/bauer-group/IP-CoolifyMigration/commit/682a3d482787fd79d8ed6b96acfcca691f8d1bbd))

- **f2**: Stopped cleanly, then probed patiently
  ([`087c1bc`](https://github.com/bauer-group/IP-CoolifyMigration/commit/087c1bcda4c748e584b6978a63572fc78393b042))

- **rollback**: Restarted source via /restart
  ([`d063a14`](https://github.com/bauer-group/IP-CoolifyMigration/commit/d063a1439dac98901a6e2c3cfa54857964cab968))

- **services**: Fixed compose service creation
  ([`48613ba`](https://github.com/bauer-group/IP-CoolifyMigration/commit/48613ba5da4414c1cc9d1783dc42c01007bb527f))

### Build System

- Moved development onto Python 3.14
  ([`b4f9538`](https://github.com/bauer-group/IP-CoolifyMigration/commit/b4f95385393169fe68cea8e4e932e0dfa63d4e26))

### Chores

- Ignored the e2e probe scratch file
  ([`35461e7`](https://github.com/bauer-group/IP-CoolifyMigration/commit/35461e748fff25c1e172759cce1ae1de713551f5))

- Ignored uv.lock, and said why
  ([`05cfdcd`](https://github.com/bauer-group/IP-CoolifyMigration/commit/05cfdcd7206edcd86c3d1ba9eeb0864f72444ce3))

### Documentation

- Documented the wired engine and the integration rig
  ([`ed0f100`](https://github.com/bauer-group/IP-CoolifyMigration/commit/ed0f10025630731d439d2aaea016c2422833fc75))

- Noted the instance API must be enabled
  ([`9db2676`](https://github.com/bauer-group/IP-CoolifyMigration/commit/9db2676cab5eff65b4919b5cd20759dcf73ed3e5))

- Recorded what the e2e rig disproved
  ([`f14869b`](https://github.com/bauer-group/IP-CoolifyMigration/commit/f14869be1ca639ee8953775a453ecaa04f66e6da))

- Recorded what the real F2 migration proved
  ([`8d773a5`](https://github.com/bauer-group/IP-CoolifyMigration/commit/8d773a557ace5f9ce6e5b18b0eef6b6548571909))

### Features

- **core**: Added Coolify migration toolkit foundation
  ([`e2a1ef5`](https://github.com/bauer-group/IP-CoolifyMigration/commit/e2a1ef5fe2d1020482b0f8d635d41d07b612f7ac))

- **engine**: Wired F1 and F2 end to end
  ([`dc8b580`](https://github.com/bauer-group/IP-CoolifyMigration/commit/dc8b580e6ffe56a6e7eca240c15a4b840068ef6a))

### Refactoring

- **drift**: Made drift advisory and added image-tag analysis
  ([`0488991`](https://github.com/bauer-group/IP-CoolifyMigration/commit/0488991581bf4c380fe97abf2c75729bda65e657))

### Testing

- **e2e**: Added a real Coolify test rig
  ([`caa7ab6`](https://github.com/bauer-group/IP-CoolifyMigration/commit/caa7ab6f9293d6bf18b5dee918e8f289dc81dc8c))

- **e2e**: Covered every engine and shape live
  ([`2890b76`](https://github.com/bauer-group/IP-CoolifyMigration/commit/2890b76a617d050723a99264818f1e2e1cd316a7))

- **engine**: Covered what the rig found, in units
  ([`3382e69`](https://github.com/bauer-group/IP-CoolifyMigration/commit/3382e69f898af857b608d7df872e60782c95cc02))


## v0.0.0 (2026-07-15)

- Initial Release
