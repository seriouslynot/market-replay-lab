# Replay ITCH through the ledger and durable journal

`market-replay-lab` reconstructs the visible Nasdaq book and checks eligible `E` executions against the reference-order matcher. It records a fixed command plan with a mapping from journal sequence to stock locate, file ordinal, source timestamp, message type and visible order reference. `java-trading-system` executes that plan through its existing `TradingCore` and `FileJournal`, including order admission, frozen balances, settlement, postings and recovery.

## What the plan represents

The archive prefix supplies the opening book. The planner seeds supported resting orders in price-time order. It maps additions, deletes, reductions and replacements into local place, cancel and modify commands. An `E` execution supplies size and inferred aggressor direction for an IOC probe. The IOC price cap is independent of the reported execution price. The expected maker comes from the public order reference. Hidden `P` prints remain counted source evidence. The funded adapter stops on a crossed state, auction, trade break, price-override execution, missing reference, or a window with an uncovered `E`. Seed orders outside engine limits are counted and omitted from the local book. The source priority check retains the full visible source state.

The two test identities represent maker and taker roles. Each receives enough synthetic cash and inventory to cover the sum of its planned buy reservations and sell quantities. This conservative bound includes the opening book and the IOC limit caps. Funds use integer USD × 10,000 units and quantities use shares. The journal records these deposits before it records orders. The independent reconciliation sums settlement amounts, checks the posting multiset, and checks that remaining orders account for the frozen balances. A separate zero-balance trial reuses source prices and sizes to test the expected cash and inventory denials.

The execution driver checks each local journal record against the planned command and outcome. At restart it reads the recovered prefix, checks each record's identity and sequence, and applies the missing suffix. Only the journal determines the resume point. A new run directory can import the seed journal. Its writer lock and stored plan digest enforce a single writer and fixed command plan for later retries. At each group boundary the driver calls `TradingCore.flush()` before a successful completion. [Engine design](https://github.com/seriouslynot/java-trading-system/blob/main/docs/itch-ledger-journal-plan.md)

## Run on macOS

Build `:engine-core:jar` in `java-trading-system` with JDK 21 using `./gradlew :engine-core:jar`. Run these commands from `market-replay-lab`. The example uses the December 10, 2025 archive and a five-second continuous-trading window. Set the revision argument to the engine build used by the run.

```sh
ENGINE_JAR=../java-trading-system/engine-core/build/libs/engine-core.jar
ENGINE_REVISION=$(git -C ../java-trading-system rev-parse --short HEAD)
ITCH_ARCHIVE="$HOME/Downloads/S121025-v50.txt.gz"
mkdir -p .build data
javac -encoding UTF-8 -cp "$ENGINE_JAR" -d .build src/ItchHistory.java src/ItchShadow.java src/ItchLedgerReplay.java
CP=".build:$ENGINE_JAR"
java -cp "$CP" ItchLedgerReplay plan "$ITCH_ARCHIVE" AAPL 2025-12-10 09:40:00 09:40:05 data/funded-plan "$ENGINE_REVISION"
java -cp "$CP" ItchLedgerReplay run data/funded-plan data/funded-seed GROUP 256 seed
mkdir data/funded-every data/funded-group
cp data/funded-seed/trading.journal data/funded-every/
cp data/funded-seed/trading.journal data/funded-group/
java -cp "$CP" ItchLedgerReplay run data/funded-plan data/funded-every EVERY_RECORD 1 all
java -cp "$CP" ItchLedgerReplay run data/funded-plan data/funded-group GROUP 64 all
java -cp "$CP" ItchLedgerReplay risk data/funded-plan data/funded-risk
```

## Run on Windows

Build the JAR with `.\gradlew.bat :engine-core:jar` in `java-trading-system`. In PowerShell, from `market-replay-lab`, use the Windows classpath separator.

```powershell
$Jar = (Resolve-Path '..\java-trading-system\engine-core\build\libs\engine-core.jar').Path
$Revision = git -C ../java-trading-system rev-parse --short HEAD
$Archive = Join-Path $HOME 'Downloads\S121025-v50.txt.gz'
New-Item -ItemType Directory -Force .build, data | Out-Null
javac -encoding UTF-8 -cp $Jar -d .build src/ItchHistory.java src/ItchShadow.java src/ItchLedgerReplay.java
if ($LASTEXITCODE -ne 0) { throw 'ItchLedgerReplay compile failed' }
$Cp = ".build;$Jar"
java -cp $Cp ItchLedgerReplay plan $Archive AAPL 2025-12-10 09:40:00 09:40:05 data/funded-plan $Revision
java -cp $Cp ItchLedgerReplay run data/funded-plan data/funded-seed GROUP 256 seed
New-Item -ItemType Directory data/funded-every, data/funded-group | Out-Null
Copy-Item data/funded-seed/trading.journal data/funded-every
Copy-Item data/funded-seed/trading.journal data/funded-group
java -cp $Cp ItchLedgerReplay run data/funded-plan data/funded-every EVERY_RECORD 1 all
java -cp $Cp ItchLedgerReplay run data/funded-plan data/funded-group GROUP 64 all
java -cp $Cp ItchLedgerReplay risk data/funded-plan data/funded-risk
```

Choose fresh directories for plans and independent runs. For a process-crash exercise, copy the seed journal into a fresh run directory, choose an `E` in the `WINDOW` rows of `source-commands.csv`, and append `after:<journal_sequence>` to the `GROUP 64 all` invocation. The JVM halts with exit code 77 after forcing the batch and before returning success. Run the same command without that fault argument against the same directory to recover the prefix and finish. `before:<journal_sequence>` halts with the group still buffered, before the file write. This exercises process restart. Storage and power-loss scenarios require their own fault tests.

`manifest.json` records the raw archive digest, declared trade date, units, window, plan digest and coverage. The local plan and journal files are the intermediate inputs for repeat testing. Each run's `report.json` contains the recovered prefix length, applied records, new journal bytes, account balances, checked book and posting digests, and stage timings. The timed loop excludes the archive scan, initial book recovery and final reconciliation. Each policy runs the same ordered command suffix at full speed. Commit-batch P99 measures the batch from first command to completed flush. It covers a different interval than a paced request's arrival-to-acknowledgement delay.

[Measured AAPL funded replay](../results/itch-ledger-aapl/README.md)

## Full session with sharded journals

The optional funded mode of `ItchShadowDay` runs every stock directory entry on its owning worker. Each symbol has two synthetic accounts. Each starts with 10^17 cash units (USD × 10,000) and 10^12 shares. A crossed book suspends local matching. The driver cancels the simulated outstanding orders, carries both account totals into the next epoch and seeds the supported public book once uncrossed. Those administrative commands count toward journal size and work. An `E` probe compares the inferred IOC with the visible maker. A `C` reduces visible size. Auctions and hidden prints have separate source counts. The ledger settles only the simulated matches.

Use the [full-day setup](itch-shadow-day.md) to generate the weights and set `ENGINE_JAR` and `ITCH_ARCHIVE`. Build the companion engine with the terminal eviction methods on both `TradingCore` and `MatchingEngine`. With the two repositories side by side, run from the lab on macOS.

```sh
ENGINE_REVISION=$(git -C ../java-trading-system rev-parse --short HEAD)
javac -encoding UTF-8 -cp "$ENGINE_JAR" -d .build src/ItchHistory.java src/ItchTradeExport.java \
  src/ItchTradeShards.java src/ItchShadow.java src/ItchBatchPool.java src/ItchShadowDay.java src/ItchReplayTiming.java src/ItchJournalAudit.java
java -Xms3g -Xmx9g -XX:+UseG1GC -Xlog:gc:file=data/funded-gc.log \
  -Ditch.shadow.journalBatch=8192 -Ditch.shadow.weightFile=data/day-profile/day-symbols.csv \
  -cp ".build:$ENGINE_JAR" ItchShadowDay "$ITCH_ARCHIVE" data/funded-day "$ENGINE_REVISION" 8 256 rapidgzip 6
python3 src/audit_funded_day.py data/funded-day ".build:$ENGINE_JAR" --symbol AAPL
```

The batch limit is per worker across symbols. Each UTF-8 row contains the symbol, epoch, source file ordinal and a `JournalCodec` record separated by tabs. The inner CRC covers the core record. The envelope supplies routing metadata. Workers force full groups and the final nonempty group before reporting success. The output is a bulk replay benchmark with no client acknowledgement path. It can consume tens of gigabytes. Use a fresh directory for each run.

The audit checks CRCs, source ordinal order, per-symbol epoch and sequence continuity, funding carry, and observed counts against the completed run. It re-executes one selected symbol in a fresh core, compares each generated journal entry and checks balances after fills. Its time is separate from replay. The earlier single-symbol `FileJournal` experiment covers process restart. Recovery of an interrupted multi-symbol run from the worker files remains separate work.
