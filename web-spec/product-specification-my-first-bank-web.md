# **Product Specification: My First Bank**
*Official Czech name: Dětská Rodičovská Banka.*

> **Status and platform (web version):** This document is the new consolidated normative basis for the web application `My First Bank` run on its own Raspberry Pi 5 in a single container (Python/Django, SQLite on NVMe). The original Android specification remains untouched as an archive (`android-spec/` in the archived `my-first-bank-specs` repository); in case of conflict, this web document prevails. The domain rules (ledger, interest crediting, matching, corrections, import/export) are taken from the approved Android version unless replaced in this document by a web mechanism. "Transaction" = operation (or its item); rates are entered in integer units of 0.01 percentage point (TIM-022), not as decimal numbers.
>
> **Access:** The application is available only on the home LAN and via a VPN overlay (e.g. Tailscale), never publicly on the internet. The operational (host) level of the Pi — volume backup, container update, system NTP time — is outside the application; the application only documents it as a recommended operational procedure (see SPR-011 point 6 and DAT-017).

## **1\. Introduction and context**

### **Problem (Why we are doing this)**

Standard bank products and financial education fail for children for two main reasons: **time scale** and **low motivation**. The monthly or annual interest cycle of a conventional bank is too long for a child's perception of time ("a month is like an eternity for an eight-year-old child"). Real market interest rates also generate negligible amounts from children's savings, which cannot demonstratively show the power of **compound interest**. Children thus do not see the point in deferring consumption, prefer an immediate purchase of sweets or trinkets, and do not build a habit of long-term saving.

### **Goal (What we want to achieve)**

Create a straightforward web application running on a home Raspberry Pi 5 (in a container), which functions as a family microbank managed by a parent in a web browser on his devices. The application simulates the real world of finance in an **accelerated and motivating environment**:

> * Teach children the principles of saving, compound interest and financial planning (deferred consumption).
> * Train self-control and eliminate impulsive purchases thanks to rules for withdrawals.
> * Provide the parent with an easy-to-use tool without the need to set up real children's accounts or pay fees, and thereby support him in his guiding role through the world of finance for a child or children.

### **User value (Why users will appreciate it)**

> * **For the child:**
  * **Weekly cycle:** An ideal crossroads between maintaining attention (short response) and training patience. Every week he sees the real fruit of his self-control.
  * **Visuals & Gamification:** He sees how "money earns more money", he can use parental matching (contribution) and plan his goals via the Future Simulator.
  * **Concrete goals:** Dividing finances into envelopes gives the child a sense of autonomy over his own money.
> * **For the parent:**
  * **Educational lever:** The ability to set a motivating interest rate (e.g. 1–2 % per week) and operationally introduce rewards for correct financial behavior.
  * **Control and security:** Everything runs on the parent's server (Raspberry Pi), protected by parent account login and write mode/child view mode (Part II, Section 6). The child has no way to falsify data.
  * **Privacy and independence:** No public cloud, public registration, subscription or sharing of personal data; the application runs on its own Pi on the home network/VPN.

### **What, conversely, is not a goal**

* The goal is not to dictate one specific way of teaching financial literacy nor to support the widest possible range of such ways \- this application is a tool and how exactly the parent uses it with his children \- what interest rates he chooses, what bonuses he chooses, if any at all, is purely up to the parent's decision and his approach to education.
* This openness and the fact that it is the parent who manually performs / approves all operations go hand in hand with the fact that, ultimately, it is precisely the parent who is responsible for ensuring that the child will not "game the system" that they have agreed together.
* The goal is not a bulletproof application against intentional falsification at the file level (a checksum detects accidental damage or incompleteness, not intentional manipulation — SPR-007): against real data loss, incorrect amounts and repeated posting, however, the application guarantees protection according to DAT/TIM/OPR/SPR/SCH within the limits of server availability. The guarantee of the exact moment of interest crediting is given by the common server tick (TIM-021) and by subsequent settlement at start/on every write (TIM-002); push notifications are not in the MVP and the detail after opening the application is authoritative.

## **2\. User Stories**

### **Persona 1: Parent (Manager of the family bank)**

> * **US1.1 – Secure access:** As a parent I want to secure the application's parent interface with a parent account and password (biometrics outside the MVP), so that children cannot themselves change balances, set interest rates or enter unauthorized deposits or withdrawals or set bonuses such as matching or parental bonus deposits.
> * **US1.2 – Managing multiple children:** As a parent I want to have profiles in the application for multiple children, so that I can manage all siblings' savings in one place.
> * **US1.3 – Entering a deposit and splitting it:** As a parent I want, after receiving physical money from the child, to enter a deposit into the application and split it into the chosen envelopes, so that the data matches reality.
> * **US1.4 – Creating financial goals:** As a parent I want to be able to create new envelopes representing children's financial goals (for example "Lego set").
> * **US1.5 – Motivating achievement of financial goals:** As a parent I want to be able to add an additional caption to each envelope (for example with a link to an e-shop), so that it motivates the child to achieve it.
> * **US1.6 – Managing envelopes:** As a parent I want to be able to manage children's envelopes. Move money between a child's envelopes, archive empty envelopes with a zero balance (without deleting; OPR-024).
> * **US1.7 – Setting rules and actions:** As a parent I want to set a weekly interest rate, possibly set a parental contribution ("Parent adds X Kč for every 1 Kč of the child" (cs: "Rodič přidá X Kč za každou 1 Kč dítěte"), e.g. 1,00 Kč of the parent for 1 Kč of the child's deposit into a specific envelope — meaning according to OPR-011; a bare "2×" / "1:1" is not used) and end the rule, so that I motivate the child to fulfilll a specific wish.
> * **US1.8 – Parental bonus:** As a parent I want to be able to deposit extra money into the child's account (envelope). This money will be tracked as a one-off bonus.
> * **US1.9 – Paying out a withdrawal:** As a parent, at the child's request I will enter a withdrawal into the application and physically pay out the money to the child.
> * **US1.10 – Data backup:** As a parent I want to be able to export the entire database to a file and import it into a new server installation, so that we do not lose history when replacing the Pi or moving to another server.
> * **US1.11 \- First launch:** During initial setup the server welcomes the parent, introduces its purpose and added value, and guides the parent through initial setup (creation of the first parent account on the setup page) and complete settlement setup (zone, rate, day, time) with calendar activation. Children, envelopes and deposits follow only after activation according to SPR-029 and SPR-030.

### **Persona 2: Child (Creator of savings)**

> * **US2.1 – Overview of finances:** As a child I want to look at my envelopes in the web application on the parent's device, so that I can see exactly the overall account status and the status of individual envelopes, how much money I saved, how much the parent added and how much interest I earned.
> * **US2.4 – Tracking compound interest:** As a child I want to see credited interest in the detail / possible summary banner when opening the application, so that I am happy that my money works by itself. The detail after opening is guaranteed; the banner is only a help without a guarantee of display time and without push delivery (TIM-021, Part II, Section 7).
> * **US2.5 – Future Simulator \- of existing financial goals:** As a child I want to see in each envelope an estimate of in how many weeks I will reach my goal given the envelope's current state (current balance & current interest) and an entered expected weekly deposit in the following weeks. (Does not consider matching)
> * **US2.6 – Future Simulator \- of potential financial goals:** As a child I want to be able to simulate in how many weeks I would save a specific amount given a specific starting balance, weekly deposit and interest crediting. Or how much I would save in total over a specific number of weeks. (Does not consider matching)
> * **US2.7 \- Displaying the history of operations and items:** As a child I want to be able to look at the history of movements on the account (or in individual envelopes) and see deposits, withdrawals, interest, bonuses in the form of matching deposits.

## **3\. Functional requirements**

### **3.1 Profile and Authentication**

> * **FR1.1 Multi-profile support:** The application must allow creating and managing $N$ child profiles under one family bank. The number of child profiles is not limited by the number of parent accounts.
> * **FR1.2 Parent accounts, no anonymous reading:** The bank has one or more equal parent (administrator) accounts; roles and permissions are not distinguished in the MVP. Without login the browser sees only the login page and, while no parent account exists, the setup page (Part II, Section 6, point 10), no bank data. Child profiles are not login accounts. In a logged-in session in child view mode (Part II, Section 6) the viewer sees all profiles, all envelopes including archived ones, their history and simulators; separation of siblings is ensured by the parent's physical supervision. This is not an isolated "child account".
> * **FR1.3 Unlocked session for parent writes:** Any parent write (change of settings, child's deposit and parent bonus, transfer between envelopes, adjustment of interest, matching setup, withdrawal, correction, archiving, change of rate/schedule/zone/matching, export, import) requires a valid logged-in session with active write mode according to Part II, Section 6 (last password verification or saved parent change at most 15 minutes ago, and last password verification at most 60 minutes ago; after this time or manual locking only child view remains). Automatic settlement by the server tick does not require an unlocked session; time and consistency blocks apply to it in the same way. Reading in child view does not require unlocking; file export requires fresh password verification according to Section 6.
> * **FR1.4 Parent password:** A parent account is created with a password (at least 10 characters, checking of common passwords). Only an Argon2id hash with a random salt for each account is stored; no plaintext. A short numeric PIN is not used as a web login secret. The server session uses cookies with flags according to Part II, Section 6. A forgotten password has no recovery in the application or by email; it is recovered by the server operator using a local procedure on the Pi (Django CLI) according to Section 6.
> * **FR1.5 Authentication of parent actions via biometrics / passkeys:** Outside the MVP. Web passkeys/browser biometrics require HTTPS and are a possible future extension; in the MVP password verification and write mode are authoritative.
> * **FR1.6 Child access:** Child access includes only "view" actions within a logged-in session in child view mode; the child itself has no way to manipulate the account or create envelopes or move money between them. A child account does not exist.

### **3.2 Envelope System and Financial Structure**

> * **FR2.1 Envelopes (Financial goals):** A parent can create envelopes for a specific child (name, target amount, caption). The number of envelopes has no fixed maximum; it is governed only by lifecycle state (archiving at zero OPR-024 and OPR-026). Every entered amount and every envelope balance is subject to `MAX_MONEY_HALERS = 99 999 999,99 Kč` according to DAT-015; an operation that would exceed it is rejected in full (interest is clamped instead, TIM-023). Metrics and child totals have no separate limit. The only size limits are the import limits of SPR-026 (80 MiB ZIP, 64 MiB `data.json`); there is no capacity ceiling (SPR-027).
> * **FR2.2 Default envelope:** The default envelope will be named "Savings"; it cannot be deleted or archived separately; renaming is possible (OPR-022).
> * **FR2.3 Detailed balance:** A child profile must display the total balance across envelopes and each envelope must record and display its current balance.
>   Total balance \= sum of the balances of all envelopes
> * **FR2.4 Consolidated account metrics:** Every child profile must record for all time, regardless of the target envelope:
  1. *Own deposits* (cs: "Vlastní vklady") (Money deposited by the child).
  2. *Bonuses* (cs: "Bonusy") (Money obtained through a contribution \- parental matching, or a one-off deposit from the parent).
  3. *Interest earned* (cs: "Získané úroky") (Interest credited from compound interest).
  4. *Withdrawals* (cs: "Výběry") (Withdrawn money).
> * **FR2.5 Accumulated envelope metrics:** Each envelope must also record for all time:
  1. *Own deposits* (cs: "Vlastní vklady") (Money deposited by the child).
  2. *Bonuses* (cs: "Bonusy") (Money obtained through a contribution \- parental matching, or a one-off deposit from the parent).
  3. *Interest earned* (cs: "Získané úroky") (Interest credited from compound interest).
  4. *Withdrawals* (cs: "Výběry") (Withdrawn money).
  5. Internal transfers (cs: "Interní převody") (Money transferred from another envelope or transferred to another envelope).
> * **FR2.6 Metrics are informational only:** Consolidated account metrics & accumulated envelope metrics are informational only and do not serve as a source of truth for financial operations such as balance calculation, interest crediting, deposits, withdrawals, transfers, etc.
> * **FR2.7 Distribution of deposits:** For a new deposit the parent enters the total amount and manually distributes it in the interface into individual envelopes if there are more than the one default. The undistributed remainder goes automatically into the default envelope "Savings" and is explicitly stated in the confirmation summary (OPR-001).
> * **FR2.8 Transfers of deposits between envelopes:** In the envelope from which the money is moved, the money is subtracted from the "Internal transfers" (cs: "Interní převody") metric and in the envelope that receives the money it is conversely added to "Internal transfers" (cs: "Interní převody"). The remaining accumulated metrics "Own deposits" (cs: "Vlastní vklady"), "Withdrawals" (cs: "Výběry"), "Bonuses" (cs: "Bonusy") and "Interest earned" (cs: "Získané úroky") remain unchanged in both the source and target envelopes. Transfers between envelopes are not penalized in any way.
> * **FR2.9 Archiving an envelope:** Only an envelope with a zero balance can be archived. When attempting to archive an envelope with a non-zero balance, the application displays information that the balance must first be withdrawn or transferred to another envelope. When archiving, the envelope is not physically deleted, it is only marked as archived, and in the UI it is moved to the end of the envelope list into the part of the list marked as "Archived envelopes" (cs: "Archivované obálky"), so that it remains reachable and the history of operations and items can be viewed. Such an envelope is also hidden in all menus manipulating envelopes \- it will not be possible to select it when choosing an envelope for a deposit, withdrawal, transfer, etc., and therefore it will not be possible to deposit money into it, transfer money to it, etc.
> * **FR2.10 Non-negative balance:** The system does not allow a negative balance. More than the current balance cannot be withdrawn from an envelope or transferred from it. Neither a loan nor debt is a supported domain concept (DAT-006): an attempt at a withdrawal/transfer/correction above the available balance is rejected in full without a partial write (DAT-011/4); error text according to the template in Part II, Section 5, point 7 ("available vs. required").

### **3.3 Operations and items (marked as transactions in the original text)**

* **FR3.1 Currency and financial operations:** The currency is CZK. All monetary values are internally represented in the smallest currency unit as an integer (halers). Interest is paid in whole halers and the unpaid sub-haler remainder is carried per envelope (TIM-022 point 4); the rate is entered in integer units of 0.01 percentage point (TIM-022).
* **FR3.2 Corrective operations (corrections):** The system allows the parent to make a correction using an item `CORRECTION` according to DAT-002, DAT-003 and DAT-007. For example, if the parent enters an amount incorrectly (e.g. 5000 instead of 500), the system allows the parent to make a corrective operation that subtracts \-4500. A corrective operation cannot cause a negative balance. If a corrective operation would subtract more than the balance, such a corrective operation cannot be entered. When entering a corrective operation, the parent can choose which metric (if any) the corrective operation is counted into: a positive correction increases the chosen metric and a negative one decreases it, with the exception of the withdrawals metric, where the opposite direction applies according to DAT-003 (a positive correction decreases the withdrawals metric, a negative one increases it) \- e.g. the child's own deposits, bonuses, withdrawals, interest earned.
* **FR3.3 Ledger:** The system maintains an immutable ledger of financial items. Each operation has a stable `operationId` and canonical order `operationSequence`; each item carries a link to the child and the envelope with its historical name, type (`CHILD_DEPOSIT`, `PARENT_BONUS`, `MATCHING`, `INTEREST`, `WITHDRAWAL`, `TRANSFER`, `CORRECTION`), the change in balance in halers and a note. Details DAT-001 to DAT-015, OPR-001 to OPR-017 and the portable schema.
* **FR3.4 Overview of operations and items:** The application UI will allow displaying an overview of operations and items.
* **FR3.5 Comments on operations:** For every deposit, withdrawal, parental bonus and correction, the parent has the opportunity to add a comment to the operation so that both parent and child have a better overview and context of movement on the account over time.
* **FR3.6 Automatic supporting records for operations:** Automatic impacts (interest, matching) carry structured period supporting records — a cycle breakdown (TIM-024) and the matching outcome on the deposit item (OPR-017); a free-text comment does not replace them. A parent note remains optional (DAT-002).
* **FR3.7 Operations cannot be entered in the past:** An operation cannot be entered for a past date, as such an operation would cause inconsistencies in settlement. If, for example, the parent forgot to enter a deposit or withdrawal, he must add it with the current date and can note in the comment that the deposit should have been entered earlier.

### **3.4 Interest engine and Settlement**

> * **FR4.1 Weekly automatic settlement:** Once a week, at the set day and time (e.g. Sunday 18:00), the system calculates interest for each envelope. The first short period after activation / creation of an envelope and the transitional period after a schedule change use the full weekly rate without pro-rating and without a minimum of 7 days (TIM-007 point 4, TIM-009 point 4).
> * **FR4.2 Interest calculation:** Interest is calculated in units according to TIM-022 as a % of the envelope's **total current balance** and is posted as an item of type INTEREST of the operation `interest:<cycleId>`, thereby increasing the envelope's balance. The "Interest earned" (cs: "Získané úroky") metric is derived from this item. Paid-out bonuses such as matching or a one-off bonus are of course part of the interest-bearing base, because they are part of the total current balance.
> * **FR4.3 Individual rate:** The interest rate is configurable globally and per envelope (e.g. a global rate of 1 % per week, which applies to all envelopes that do not have their own interest rate set. An envelope with a long-term goal has 2 % per week set by the parent).
> * **FR4.4 Interest rate for interest calculation:** The interest rate valid at the moment of weekly settlement is applied to the entire balance. The full rate even for a shorter transition (e.g. 3 days when changing Sun→Wed) or minutes since the deposit; the parent is responsible for the frequency of targeted changes (TIM-009 point 4). The UI, when creating an envelope and when changing the day/time/zone, will explicitly show: "The first interest after this change will be at the full weekly amount even for a shorter period." (cs: "První úrok po této změně bude v plné týdenní výši i za kratší období.") When saving an effective rate whose weekly equivalent lies outside 0.1–5 % per week the summary warns (does not block): "Attention: X % per {week|month|year} ≈ Y % per year (1 % per week ≈ 68 % per year; banks give ~2 % per year)." (cs: "Pozor: X % {týdně|měsíčně|ročně} ≈ Y % ročně (1 % týdně ≈ 68 % ročně; banky dávají ~2 % ročně)."); when increasing the rate ≤7 days before the nearest due date it adds: "The increase will, after subsequent settlement, be applied in full even to a shorter period." (cs: "Zvýšení se po doúčtování použije v plné výši i na kratší období.") The ranges according to TIM-022 do not change, no cooldown is introduced.
> * **FR4.5 Changing the global rate:** If the global rate changes, all envelopes that do not have an individual rate set are governed by this new global rate.
> * **FR4.6 Interest can never be negative:** The lowest possible settable interest rate is 0%. This is a children's educational application; it is not appropriate for a parent to devalue children's savings.

### **3.5 Withdrawal logic**

> * **FR5.1 A withdrawal proceeds as follows:**
  * The child goes to the parent saying he wants to withdraw money.
  * The parent enters a withdrawal from the selected envelope.
  * The system checks whether there are sufficient funds in the envelope
    * If yes, it subtracts the funds from the balances and adjusts the withdrawal metrics and the parent physically pays out the money to the child
    * If not, the system rejects the entire operation without a partial write using the template according to Part II, Section 5, point 7: reason + "available balance {A} Kč, required {B} Kč" (cs: "dostupný zůstatek {A} Kč, požadováno {B} Kč") + what remains (nothing was saved) + link to an action (reduce the amount / choose another envelope). Loans are not supported.
> * **FR5.2 Withdrawals are without sanctions (MVP):** A withdrawal by itself leads to no automatic sanction. If the parent evaluates that a withdrawal would require a sanction, he has the option to agree this with the child and possibly manually reduce the interest rate or turn off matching. The MVP remains immediate without sanction.

### **3.6 Gamification and Incentives**

> * **FR6.1 Parental contribution (matching):** A parent can set a contribution rule ("Parent adds X Kč for every 1 Kč of the child" (cs: "Rodič přidá X Kč za každou 1 Kč dítěte"), e.g. 1,00 Kč of the parent for 1 Kč of the child's deposit) for deposits into a specific envelope. Meaning according to OPR-011; range 0.01–10.00 and HALF_UP precision according to OPR-012. A bare unlabeled "2×" must not be the only information about the meaning.
> * **FR6.2 Matching rules:** When creating matching, the parent can specify the date until which the bonus is active, the maximum total (accumulated) amount that can be obtained through this specific matching (matching budget) and the minimum deposit from which matching applies. Each envelope can have only one active matching at a time.
> * **FR6.3 Matching applies only to the child's deposits:** Transfers between envelopes, or a bonus from parents, are not matched.
> * **FR6.4 End of matching:** Matching expires either on the date entered when it is created, or by exhaustion of the total amount, or the parent can end it manually.
> * **FR6.5 Future Simulator:** See US2.5 and US2.6. The simulator must use the same pure weekly calculation function as the settlement engine (TIM-022 point 5) and the result-state contract according to TIM-025.

### **3.7 User interface and experience (UI and UX)**

* **FR7.1 Overview of interest and bonus status:** The UI must display the default interest for the entire account and, if there are specific settings for envelopes, also:
  * A special interest rate for a specific envelope or envelopes (effective rate with an individual/inherited flag; units and range according to TIM-022).
  * Bonuses (e.g. active matching) for specific envelopes (active/inactive status; meaning of the coefficient as a parental contribution according to OPR-011, never a bare "2×").
* **FR7.2 Home page:** must display the total balance on the account and an overview of individual envelopes, where the following will be visible at first glance:
  * Envelope name (financial goal, current name; history uses the historical name according to DAT-004)
  * Current balance in the envelope
  * Current interest rate \+ info about the envelope's bonus (whether the rate is individual or inherited is shown in the envelope detail)
  * If the envelope has a target amount, also a progress bar to the target amount (the target amount and the percentage should also be visible as text, never by color alone; the text value `balance / goal` (cs: `zůstatek / cíl`) is in the screen reader label, Part II, Section 7/1)
  List structure, Archive and banners according to Part II, Section 7; input validation and normalization according to Part II, Section 5.
* **FR7.3 Envelope detail:** It should display the same information as the overview on the home page and additionally:
  * A photograph / icon of the goal (or the option to upload a photograph) \[Not in the MVP — images and their transfer are deferred\]
  * A detailed caption (and the option to edit it; limits and normalization according to Part II, Section 5)
  * The history of operations and items relating to the given envelope (with historical names according to DAT-004), with a type filter and full-text search of the note; in the child summary also with an envelope filter \[MVP — Part II, Section 7/1\]
  * Envelope metrics and simulator according to FR7.4; the sentence "Of that, interest: X Kč" (cs: "Z toho úroky: X Kč") and a simple balance progress chart \[MVP — Part II, Section 7/1\]; archived envelopes and profiles read-only in the Archive (OPR-024 to OPR-027).
* **FR7.4 Consolidated account metrics as the main educational element:** These metrics should, after the current balance and progress bar, be one of the main informational elements of each envelope's detail. The child should see at first glance how much money he deposited himself vs how much money he received in interest or from the parents. Metrics are informational only and are not a source of truth for financial operations (DAT-001, DAT-003); lifetime totals include archived envelopes (DAT-005). The envelope detail and child summary display the 4 main metrics + a separate row "Unclassified corrections (total): ±X Kč" (cs: "Nezařazené korekce (součet): ±X Kč"); unclassified amounts must not be hidden in another metric or omitted (at 0, 0 Kč is shown). The envelope detail adds the sentence "Of that, interest: X Kč" (cs: "Z toho úroky: X Kč") from the interest metric and a progress chart \[MVP\].
* **FR7.5 Summaries \[MVP\]:** Summaries show old→new balance and the matching outcome (`applied`, `capped` or the reason; Part II, Section 7, point 9). Presentation extras (goal celebration, streak, "What if I had not withdrawn", backup reminder) are not part of the MVP; see `future-extensions.md`.
* **FR7.6 Trust (post-MVP):** Password-encrypted export, the "only this child" mode and a PDF report card are not part of the MVP (`future-extensions.md`). The MVP remains an unencrypted ZIP (FR8.2/SPR-007) and full child reading with physical supervision (Part II, Section 6, point 5).

### **3.8 Data management and Notifications**

> * **FR8.1 Export/Import:** The ability to generate a backup file and save it to a device / send it. Likewise the ability to restore data from a file. The detailed portable content and exclusions are set out in SPR-021 and SPR-022 and SPR-009 to SPR-011 (the entire financial history and period supporting records; without any request history, without parent account passwords and sessions). Sending the file alone does not replace verified storage (SPR-003).
> * **FR8.2 Encrypting the export file:** The export contains children's names, financial history and notes, i.e. sensitive data. Unencrypted export is a conscious limitation of the MVP: before exporting, the parent is warned about privacy and protects the file himself (storage, not sharing). \[Encryption is post-MVP: `future-extensions.md`\]
> * **FR8.3 Integrity check of the export file:** Integrity checking is set out in SPR-007 (one ZIP with `data.json` and `manifest.json`, SHA-256 of the unzipped bytes). Neither JSONC nor a separate checksum line are used. The checksum serves only to detect accidental damage or an incomplete export; it does not serve as security protection against intentional manipulation.
> * **FR8.4 Images are not part of the export in the MVP:** The export is without images according to SPR-007. \[Outside the MVP\]
> * **FR8.5 Simple export file:** The export is one unencrypted ZIP (`data.json` + `manifest.json`) according to SPR-007; it is not a direct SQLite snapshot. \[In the future the file will contain additional data, for example images\]
> * **FR8.6 Import and export are parent actions:** Only a parent can import and export data.
> * **FR8.7 Import overwrites current data:** Import replaces the entire bank in a controlled manner only after full validation of the candidate, explicit confirmation and an automatic server snapshot; before that nothing is cleared (SPR-001). Merging or partial import are not in the MVP. The duty to inform and explicit confirmation remain.
> * **FR8.8 Snapshot before import:** Because import is destructive, the server first makes a snapshot of its database file and keeps the latest three (SPR-001 point 4). A parental download of an export before import is recommended, not a precondition.
> * **FR8.9 Summary banner in the application (without push notifications):** The system may, on the next display of a page, show at most one summary banner for a processed settlement (e.g. the settlement time with information about the total interest earned over the past week).
  No guarantee of the exact display time; push notifications are not in the MVP and the browser need not be open (TIM-021 points 9–10, Part II, Section 7, points 3–5). The detail and history after opening are authoritative; the banner is only a help.

## **4\. Non-functional requirements**

### **4.1 Architecture and Platform**

> * **NFR1.1 Platform:** A Python/Django web application (templates + HTMX, without a JS build step) running in a single OCI container (Podman, or Docker) on a Raspberry Pi 5 (ARM64). Domain logic lives in a plain-Python service layer outside the views; views/templates only call domain services.
> * **NFR1.2 Server on its own Pi, no public cloud:** The application requires neither public internet nor a cloud service. The client (browser) connects to the server on the Pi only via the home LAN or a VPN overlay. If the Pi, container or network is unavailable, the data is safe at rest and, after return, subsequent settlement takes place according to TIM-002. Operational host mechanisms (volume backup, image update, NTP) are ensured by the Pi operator outside the application.

### **4.2 Security and Data**

> * **NFR2.1 Operational database:** Data are stored in the server SQLite database in the container volume on the Pi's disk (NVMe). The physical schema and transaction boundaries are set out in DAT-016; the portable backup format is independent of this schema (SPR-007).
> * **NFR2.2 Parent accounts:** During initial setup the first parent account is created with a password on the setup page of the application, which exists only while there is no parent account (Part II, Section 6, point 10). Additional parent accounts (same rights) are created by a logged-in parent. Child profiles have no login credentials.
> * **NFR2.3 Web authentication:** Django server sessions (cookies HttpOnly, SameSite=Lax), CSRF protection of all writes, Argon2id passwords, persistent throttling of unsuccessful logins and write mode/child view mode according to Part II, Section 6. Passkeys/browser biometrics are outside the MVP (they require HTTPS).

### **4.3 Usability and UX**

> * **NFR3.1 Dual UX:**
  * *Child interface:* Playful, visual, large buttons, clear progress indicators (progress bars), a minimal amount of dense text; runs in child view of a logged-in session.
  * *Parent interface:* Clear, efficient, protected by a parent account and write mode (Part II, Section 6).
> * **NFR3.2 Performance and response:** The 100 ms promise applies only to one weekly interest calculation (TIM-022) and one simulator step, without visible interface stuttering. It does not apply to the startup check, export and import — those run outside request processing with an indicator "Checking data" (cs: "Kontroluji data") according to DAT-012 and Part II, Section 7, point 6, and may take seconds.

### **4.4 Reliability**

> * **NFR4.1 Interest scheduling (best-effort):** A single server process, by tick approximately every minute (and at start and before every write), checks due cycles according to the persistent plan in the DB (TIM-021). If the Pi/container is off, subsequent settlement occurs after return; the exact moment of crediting is not promised, push notifications are not in the MVP.
> * **NFR4.2 Financial state must be deterministic:** The application must remember when settlement last occurred and, on every opening, check whether one or more settlements should have occurred since then.
> * **NFR4.3 Subsequent calculation of interest:** If, for example, the server (Pi/container) was off for several weeks, after return all missed weeks must be subsequently calculated. Before any new operation or change, due cycles are first subsequently settled according to the rules so far; a rate change applies only to the future (TIM-002). Every missed cycle has its own completion record and positive interest its own item (TIM-003, TIM-017).

## **5\. Formulas**

### **General rule for representing values**

* **Monetary values:** All amounts (C, P, V) are stored in the database and in calculations as an integer in the smallest currency unit (halers, e.g. 100,00 Kč \= 10000 halers).
* **Interest rate (r):** Expressed in integer units of 0.01 percentage point of the bank's quoted period `ratePeriod` (week, month or year; e.g. 1 % per week \= 100 units; TIM-022). Interest is always credited weekly. A decimal representation of the rate is not used.
* **Interest rounding (with carry):** In each weekly calculation, interest in halers is the whole part of the exact result plus the envelope's carried remainder; the unpaid fraction is carried to the next cycle, not rounded away:
  Interest\_t \= floor((P\_t × U × N + carry\_{t-1}) / D) and carry\_t \= (P\_t × U × N + carry\_{t-1}) mod D, where U are the rate units and (N, D) = (1, 10 000) per week, (3, 130 000) per month, (1, 520 000) per year (TIM-022 point 4); the calculation is integer-based (Python int), without floating-point numbers and without overflow (TIM-022).

### **V3.6 \- Matching**

Algorithm for evaluating matching on a deposit:

1. If IsChildDeposit \== false, matching is not applied.
2. If IsMatchingActive \== false, matching is not applied.
3. If DepositAmount \< MatchingMinDeposit, matching is not applied.
4. Calculate the parental bonus in halers from the coefficient in hundredths (C; e.g. a contribution of 1,00 Kč for 1 Kč \= C 100):
   TheoreticalBonus \= HALF\_UP(DepositAmount × C / 100) (OPR-012).
5. Calculate the actually credited bonus according to the remaining budget:
   ActualBonus \= min(TheoreticalBonus, RemainingBudget)
6. Reduce the matching budget:
   RemainingBudget \= RemainingBudget \- ActualBonus
7. If ActualBonus \< TheoreticalBonus, record the reason `capped` on the deposit item (OPR-017); a free-text comment does not replace it.
8. If RemainingBudget \== 0, matching is finally exhausted; neither a restore nor a return of time revives it (OPR-019).

### **VUS2.5 – Simulator for existing financial goals**

**Goal:** We know the target amount C, the current balance P, the expected weekly deposit V and the current interest rate r. We are looking for the **number of weeks ($n$)**.

It is assumed that the deposit is credited at the beginning of the week and bears interest at the end of the week.

Note: For simplicity we do not consider active matching\! This is because matching may be limited by budget or time, or the parent may turn it off, and the child would thus unnecessarily get an unrealistically short estimate.

Implementation uses exclusively integer rate units (TIM-022) and the result-state contract according to TIM-025: reached in a specific number of weeks, proven unattainability, not reached within the 5 200-week horizon, numerical limit, invalid input. None of the original sample functions with floating-point numbers, silent clipping to the horizon, a return sentinel or saturation to a maximum of the SQLite `INTEGER` type, nor silent clipping of input, are normative (TIM-025 point 11) and will not be used as an alternative; `N = 0` means the goal was reached in 0 weeks (the starting balance already meets the goal).

### **VUS2.6 – Simulator of potential goals**

Here you have two sub-scenarios according to what the child enters in the simulator:

**Scenario 1: Enters a target amount and wants to know HOW LONG ($n$) it will take to reach it**

The formula is **absolutely identical to that in VUS2.5** (see above). The only difference is that the variables $P$ (starting balance), $V$ (deposit) and $C$ (target amount) are not obtained from the database of an existing envelope, but the child enters them freely into fields in the application.

**Scenario 2: Enters a NUMBER OF WEEKS ($n$) and wants to know HOW MUCH IN TOTAL he will save ($C$)**

It is again assumed that the deposit is credited at the beginning of the week and bears interest at the end of the week.

The simulator contract is set out exclusively by TIM-022 (units of 0.01 percentage point, remainder carried per week, without floating-point numbers) and TIM-025 (a 5 200-week horizon, 5 result states, prohibition of sentinels and saturation, prohibition of clipping). The implementation calculates each week separately including the remainder and returns a successful amount only after all valid weeks. Input above 5 200 weeks is invalid (it is not clipped), exceeding the limit returns the numerical limit with the first invalid week (TIM-025). A number of weeks `N = 0` with other valid inputs returns the valid starting balance.

## **6\. Sample scenarios**

### **Balance**

* The child has a balance of 1000,- Kč in an envelope
* The parent adds a parental bonus of 500,- Kč
* \= The balance rises to 1500,- Kč
* \= An item of type PARENT\_BONUS is written to the ledger

### **Matching 1**

* A contribution of 1,00 Kč for 1 Kč of the deposit is set, a budget of 1000 Kč, a minimum of 100 Kč
* The child deposits 600 Kč \- this is the first deposit since matching was turned on
* \= The balance rises by 1200 Kč and matching exhausted 600 Kč of the matching budget
* \= One operation with two items is written to the ledger: CHILD\_DEPOSIT for the amount 600,- Kč and MATCHING 600,- Kč, with deposit reason `applied`.

### **Matching 2**

* A contribution of 1,00 Kč for 1 Kč of the deposit is set, a budget of 1000 Kč, a minimum of 100 Kč
* The child deposits 1500 Kč \- this is the first deposit since matching was turned on
* \= The balance rises by 2500 Kč (1500,- child's deposit and 1000,- matching) and matching exhausted the entire 1000 Kč of the matching budget, so it is finally exhausted (OPR-019)
* \= One operation with two items is written to the ledger: CHILD\_DEPOSIT for the amount 1500,- Kč and MATCHING 1000,- Kč, with deposit reason `capped`.

### **Transfer between envelopes**

* Envelope A \= 1000,- Kč
* A transfer of 300,- Kč from envelope A to envelope B is entered
* \= The balance of envelope A decreases to 700,- Kč and 300,- Kč is subtracted in envelope A's "Internal transfers" (cs: "Interní převody") metric
* \= The balance of envelope B increases by 300,- Kč and 300,- Kč is added in envelope B's "Internal transfers" (cs: "Interní převody") metric
* \= If envelope B had active matching, it was not applied because this is an internal transfer.
* \= An operation with two items of type TRANSFER is written to the ledger.

### **Interest**

* Envelope A balance \= 1 000,- Kč  
* Interest rate for envelope A \= 1 %  
* Settlement has occurred  
* \= During the settlement, interest is calculated \= 10 Kč  
* \= An item of type INTEREST (operation `interest:<cycleId>`) is written to the ledger with a period breakdown according to TIM-024
* \= The balance of envelope A is 1 010 Kč

### **Missing settlements for recent weeks**

* The Raspberry Pi (server) was switched off for 3 weeks  
* The application container starts  
* As the first thing after startup, it checks the settlement status \- before allowing the user to perform any action.  
* The last settlement took place 3 weeks ago, so 3 settlements are missing  
* \= When the server starts, the due settlements are first settled according to the existing rules — only then are new operations and changes permitted (TIM-002). Each of these 3 settlements has its own completion record, and positive interest has its own INTEREST item.

---

# Part II — Normative rules (DAT/TIM/OPR/SPR/SCH)

## Overview of the normative sections

This part (part II of the consolidated specification) contains the normative provisions DAT/TIM/OPR/SPR/SCH for the web application. The domain guarantees are taken from the approved specification of the local Android application (archived in the `my-first-bank-specs` repository), unless they are explicitly replaced below by a web/server mechanism; the mapping of rule identities is in `web-spec/archive/android-web-mapping.md` of that archived repository. The mobile mechanisms of the original version (Room, WorkManager, PIN bound to the phone, Android system backup, phone process lifecycle) are replaced in this version by server mechanisms: a single Django process in a container on a Raspberry Pi, an SQLite operational database, a server tick and the server system clock (TIM-010), parent accounts and browser sessions (section 6).

The approach to further work and the guardrail against unnecessary complexity are in `web-spec/revision-status.md` §7.

## 0. Common patterns and reasons for restrictions (editorial overview; does not change behavior)

This section prescribes nothing new. It summarizes recurring patterns and refers to their authoritative locations. It preserves the specific exceptions and atomic ranges of individual actions. In case of a conflict between this overview and the DAT/TIM/OPR/SPR/SCH provisions below, those provisions prevail.

### 0.1 Common serialized domain path

All writes — financial operations, cycles and ordinary non-financial changes — use the same serialized domain path for reading, validation, and writing. The UI, the server tick, and any other trigger must not write outside it. Physical enforcement of serialization, and readiness is specified in DAT-017; physical tables and indexes in DAT-016. Authority: DAT-010 point 5 for financial operations; TIM-002 point 8 and TIM-017 point 7 for cycles and the schedule; TIM-018 and OPR-028 for ordinary changes.

### 0.2 Atomic ranges (each action has its own range)

Common rule: an interruption leaves either the entire range or nothing from it; never half of it. Ranges are not merged; for example, an entire multi-week catch-up is not one atomic operation (TIM-010 point 4).

| Action | Atomic range | Authority |
| --- | --- | --- |
| Financial operation | All its items in one database transaction. A partial intermediate state is not history. A limit rejects the entire operation. | DAT-010 point 4; DAT-015 point 4; physically DAT-016 |
| Cycle and schedule | Completion of the cycle, its possible financial operation and items, and advancing the persistent schedule to the next cycle in one transaction. This also applies to a zero cycle without an operation. | TIM-003 point 4; TIM-017 point 6; TIM-024 point 8; physically DAT-016 |
| Ordinary non-financial change | Verification of the request token, the domain change and its `request_results` row in one transaction (activation, schedule change, profile, envelope, rate, matching included). | TIM-018; OPR-028 points 3–4; OPR-029 point 4; physically DAT-016 and DAT-017 |
| First configuration and bank switch | The first configuration as a whole; on import, the entire bank in one transaction (the parent account is outside the bank, SPR-001 point 7). | SPR-030; SPR-001; physically DAT-016, DAT-017, and SPR-031 |

### 0.3 Idempotence and repetition (one pattern, different IDs and lifetimes)

| Request type | ID and repetition | Collision and other context |
| --- | --- | --- |
| Financial operation | The ID is created before the first attempt and is used as `operationId` (DAT-010 point 7). A repetition with identical input returns the original result before a new evaluation (DAT-010 point 8). | Different input with the same ID is an error without changing data (DAT-010 point 9). Two new confirmations have different IDs and are two operations (DAT-010 point 10). An interruption after writing is looked up by ID, without a replacement operation (DAT-010 point 11). |
| Cycle | Deterministic `cycleId` (the decimal `scheduledFor`) and `operationId = interest:<cycleId>` (TIM-017 points 3 and 7). Completion is verified before processing; it is not derived only from the last `INTEREST` item (TIM-003 point 6). | Repeating a completed cycle posts nothing even if the balance or rate has changed (TIM-003 point 6). A stale trigger for a replaced future instant posts nothing; it reloads the current plan (TIM-017 point 6). |
| Ordinary change | One-time request token created when the form is rendered, stored with its result in `request_results` (TIM-018 points 1–2). | A repeated token returns the stored result; a token with an invalid signature, for another form, older than 30 days or issued before the last import is rejected without a change (TIM-018 point 3; OPR-028 point 3). |

### 0.4 Confirmation of a changed summary (financial DAT-011 and non-financial OPR-029)

Common principles: the confirmation is bound to the specific displayed scope and impacts; a preview reserves nothing. A relevant change requires a new summary, a new confirmation, and a new UUID. Waiting does not hold a database transaction. The mere passage of time, nor a database change that does not alter the verified conditions, requires a new confirmation.

- Financial operation: a change in impacts relative to the summary being confirmed means no partial saving and a new confirmation (DAT-011 points 1–3). An impermissible operation is rejected without a substitute action (DAT-011 point 4). What is not a relevant change and the prohibition on holding a transaction while waiting are specified in points 5–6.
- Ordinary non-financial change: a change in default values, scope, or state impacts including matchings being terminated means no partial saving and a new confirmation (OPR-029 points 1–2). An impermissible action is rejected without a substitute action (OPR-029 point 3). Points 4–5 specify relevance, returning the recorded success, and rejection after the context is closed; point 6 specifies atomicity of the final check with the change.
- Preserved distinction: financial confirmation addresses the operation's impacts and matching (DAT-011), non-financial confirmation addresses state impacts and matchings being terminated (OPR-029 point 2). Settling due cycles takes precedence over both (TIM-002).

### 0.5 Reasons for write restrictions (one table instead of repeating combinations)

Do not confuse: a clock warning, an operational error, and corrupted history are different situations with different remedies; only the last two block writes.

| Reason | Example of rules | Reading and export | Permitted remedy | Return to writing |
| --- | --- | --- | --- | --- |
| Clock behind the last entry | Server clock earlier than the latest recorded entry (TIM-010 point 3) | Everything works; only new interest waits until the clock passes the protective boundary (TIM-010 point 2) | Fix the Pi's clock (operator, NTP); nothing to confirm | Automatic once the clock passes the boundary; completed cycles are never repeated |
| Operational error and interruption | Incomplete check DAT-012 and DAT-014, interrupted import SPR-001, cancellation and crash | The state is unverified until a successful check; writes suspended; an export only after verification (SPR-003) | Repeat the check; an import after a crash before the switch requires a new summary and confirmation | A successful startup check and a current summary; without automatic continuation of the import after a crash before the commit (SPR-001 point 4) |
| Corrupted history and inconsistency | Ledger mismatch found by the startup check (DAT-013 to DAT-014) | Read-only only, labeled "Unverified data" (cs: "Neověřená data"), without ordinary changes and interest accrual; no automatic repair of history | Import of a healthy backup, or the operator restores a server snapshot or host backup (SPR-001 point 5) | A new successful startup check of operational data, for example after a controlled restore; mere acknowledgement does not permit writes (DAT-014 point 5) |

## 1. Data model, ledger, and consistency

DAT-001 to DAT-017 below are normative; the workflow and open points are governed by `revision-status.md` (guardrail and handover in §7).

### DAT-001 — Authoritative financial history

1. The ledger is the sole source of truth for financial balances and informational financial metrics. From the complete ledger it must be possible to unambiguously reconstruct the current balance of every envelope and all of its financial metrics.
2. Every new envelope starts with a zero balance. Every subsequent increase or decrease of a balance must be captured in the ledger. A separate change to a stored balance without a corresponding ledger entry is not permitted.
3. An envelope's balance is the sum of all recorded changes to its balance in halers. A child's balance is the sum of the balances of its envelopes.
4. Balances and metrics are not stored. The balance of an envelope is the `SUM` of its items' `balanceDeltaHalers`, each metric a `SUM` by item type and category, and the drawdown of a matching budget the `SUM` of its `MATCHING` items. With the indexes of DAT-016 this is instant at the scale of a family bank.
5. The impact of each entry on the balance and on individual metrics must be unambiguously determined by its stored data. Financial operations do not use informational metrics as a substitute for the current balance.
6. Reconstruction uses already recorded money and metric impacts. It does not recalculate historical interest or matching according to the current configuration, does not change the ledger, and creates no new financial movements. Checking interest or matching against the stored period parameters according to TIM-024 and OPR-017 does not serve to determine a new financial impact. Calculating the interest cycles not yet posted is a different operation.
7. The ledger need not allow reconstruction of the entire application. Current names, labels, configuration, and other non-financial state may be stored separately. Historical names of envelopes are retained according to DAT-004.

### DAT-002 — Immutability of posted entries

1. In normal operation, an existing ledger item cannot be changed or deleted. Immutability covers financial data, links to the child and envelope, type, time data, the parent note, and system metadata.
2. A correction of a financial datum is made with a new item of type `CORRECTION`, posted at the current moment. The original item remains preserved.
3. The MVP does not allow separate later editing of parent notes. An explanation of a financial correction can be attached as a note to the new correction item.
4. Ledger immutability in normal operation does not preclude a controlled replacement of the entire data file when importing a backup. The conditions for this operation are specified in a separate data-management block.

### DAT-003 — Direction of an ordinary correction's impact on metrics

1. In an ordinary financial correction, the parent enters a balance change `d` in halers and one category: own deposits, bonuses, interest earned, withdrawals, or none.
2. A positive `d` increases the balance, a negative `d` decreases it. A correction must not cause a negative envelope balance.
3. The change to the selected metric is determined by the application according to the following table; the parent does not enter its sign separately.

| Selected category | Balance change | Change to the selected metric |
| --- | ---: | ---: |
| Own deposits | `d` | `d` |
| Bonuses | `d` | `d` |
| Interest earned | `d` | `d` |
| Withdrawals | `d` | `-d` |
| None | `d` | `0` in all four main metrics |

4. The other main metrics and the internal-transfer metric remain unchanged by an ordinary correction.
5. A correction with the category "None" (cs: "žádná") remains a full ledger item. Its financial impact must be recognizable upon reconstruction as an unclassified correction. Unclassified corrections must not be covertly included in another main metric.
6. Main metric totals are informational lifetime totals that take corrections into account, not necessarily merely increasing historical counters; they may be negative after a correction (DAT-006).
7. For every envelope, the following check identity applies:

   ```text
   balance = own deposits (cs: zůstatek = vlastní vklady + bonusy + získané úroky − výběry + čisté interní převody + součet nezařazených korekcí)
            + bonuses
            + interest earned
            - withdrawals
            + net internal transfers
            + sum of unclassified corrections
   ```

   Net internal transfers are incoming transfers minus outgoing transfers. The identity serves as a test invariant; it does not replace the ledger as the source of truth nor permit financial operations to be calculated from informational metrics.
8. Unclassified corrections must not be hidden in the UI inside another main metric or omitted. The envelope detail and the child summary show the 4 main metrics + a separate line "Unclassified corrections (total): ±X Kč" (cs: "Nezařazené korekce (součet): ±X Kč") (when 0, 0 Kč is shown). The check identity of point 7 is a test invariant and is not shown in the UI. No fifth main metric is introduced by this.

### DAT-004 — Stable identity and historical names of envelopes

1. A child and an envelope have stable identifiers independent of the name. Financial links, grouping of history, and balance reconstruction are governed by identifiers, never by name.
2. Every ledger item retains the name of the affected envelope that was valid when it was posted. For an operation involving multiple envelopes, the historical names of all affected envelopes are retained.
3. The history displays this historical name. Renaming an envelope does not change the names stored on earlier items or their link to the same envelope.
4. Export and subsequent import must preserve historical names and stable identifiers.

### DAT-005 — Historical metrics and archiving

The following rules clarify the consequences of the original requirements FR2.4, FR2.5, and FR2.9:

1. Archiving an envelope does not delete its ledger or its accumulated metrics.
2. A child's lifetime metrics include the history of all of its envelopes, including archived ones. Archiving does not reduce the totals of own deposits, bonuses, interest earned, or withdrawals.
3. An archived envelope has a zero balance, so including it in the sum of balances does not change the child's current balance. Its historical metrics, however, may be non-zero.

### DAT-006 — No negative balance

1. Neither a loan nor debt is a supported domain concept. No operation, including a correction, may make the balance of an envelope negative; the attempt is rejected in full without a partial write (DAT-011/4) with the text of section 5 point 7 ("available vs. required" (cs: "dostupný vs. požadováno")).
2. The four main metrics are informational lifetime sums (FR2.6). They are not checked for non-negativity and never block an operation; a correction may leave a metric negative. The financial balance comes only from the ledger and is never replaced by a calculation from metrics.

### DAT-007 — Optional reference to the corrected item

1. A correction may contain a stable reference to a specific ledger item of the same envelope stored earlier.
2. The reference is optional. A correction without a reference is a general manual correction subject to the same rule of a non-negative balance.
3. The original item is neither changed nor deleted by storing the reference. Export and import must preserve the reference.
4. The reference is explanatory according to OPR-008 and introduces no further automatic financial impacts. OPR-009 specifies that there is no automatic handling of related matching, interest, and budget.

### DAT-008 — Removed

There is no separate reclassification action. Moving an amount between metrics is done by two ordinary corrections (DAT-003), for example +X in the target category and then -X in the source category, which keeps the balance unchanged and never makes it negative. The identifier is not reused.

### DAT-009 — Removed

There are no stored projections to restore: balances and metrics are computed from the ledger (DAT-001 point 4). The identifier is not reused.

### DAT-010 — Operation, its items, and atomic execution

1. One posted financial operation represents one indivisible domain action. It has a unique stable identifier `operationId` and contains one or more ledger items. Each item has its own unique identifier and a reference to its operation.
2. A transfer between envelopes of the same child is one operation with two items of type `TRANSFER`: a negative balance change in the source envelope and an equally large positive balance change in the target envelope. The sum of this operation's balance changes is zero. Changes to the net-internal-transfer metric in each envelope have the same sign as its balance change; other metrics remain unchanged.
3. One deposit split across multiple envelopes forms one operation. It contains `CHILD_DEPOSIT` items for the individual allocated amounts and all `MATCHING` items arising from this deposit. The same `operationId` does not mean that there is only a single item in each envelope; the deposit and the matching remain distinguishable.
4. All items of the operation are written in a single database transaction. If this fails, none of these changes is performed. A partially executed transfer, a partially stored split deposit, or a matching without a corresponding budget drawdown is not permitted.
5. User actions and automatic settlement both use the common serialized domain path for writing. Changes to rules or to the state of envelopes that may affect the permissibility or outcome of a financial operation must respect the same coordination. Neither the UI nor the server tick may bypass domain validation by directly changing balances or the ledger.
6. Final validation uses the current state inside the same database transaction in which the operation is stored. A check in a form or when creating a preview does not replace this validation. In particular, the permissibility of working with the envelope, sufficiency of funds, correction rules, and current matching conditions are checked.
7. The request identifier is created before the first attempt at execution and is used as `operationId` upon successful posting. When the same request is repeated, including a resumed attempt after an interruption, the same ID and input are retained. Resuming an in-progress request must preserve the data needed to look up its possible previous posting.
8. An identical request already successfully posted is not executed a second time; the application returns the original result. This check is performed before a new evaluation of rules that may have changed since the original posting. A repetition must not create additional items or draw down the matching budget again.
9. The `operationId` is the one-time request token issued by the server with the form (TIM-018). Using an already posted `operationId` again returns the original result and changes nothing; the repeated input is not re-evaluated and no hash of the input is stored. The ledger operation stores no control total: sums are computed from its items.
10. Two newly and separately confirmed requests have different IDs and represent two operations. Agreement in amount, envelope, type, or temporal proximity is by itself not a reason to merge or suppress them.
11. The interface must not present an unsuccessful or not yet posted operation as successful. If there is an interruption after a successful database write but before displaying the result, the result is looked up by ID; no replacement second operation is created. The same applies after a violation of a UNIQUE constraint: a constraint error is resolved by looking up the original success by the same ID, not by a new ID.

### DAT-011 — Change of conditions between preview and saving

1. A preview neither confirms nor reserves an entitlement to matching. The permissibility and financial impacts of an operation are always verified when it is executed, according to the current state, in accordance with DAT-010.
2. If, during final validation, the financial impacts change compared with the summary being confirmed by the parent, the operation is not posted even partially. The application explains the difference, prepares a new summary, and requests new confirmation from the parent.
3. A newly confirmed changed summary constitutes new input with a new request identifier. Even when it is saved, the current conditions must be verified again. If the financial impacts change again, the procedure with a new summary and confirmation is repeated.
4. If the originally requested operation is impermissible in the current state, for example due to insufficient funds or an archived envelope, the application rejects it and explains the reason. Without an explicit change of input, it must not reduce a withdrawal or transfer to the available balance or redirect a deposit to another envelope.
5. A mere change in the starting balance that does not change the permissibility of the operation or its confirmed financial impacts does not by itself require a new confirmation. What is decisive is not that all envelope data are unchanged, but the agreement of the operation being executed with the confirmed summary.
6. Waiting for the parent's confirmation must not hold open a database transaction or block automatic settlement. The database transaction includes only the final verification and the saving itself, not interaction with the user.

### DAT-012 — Startup check

1. The application runs the startup check (DAT-013 point 4) at every start of the server process (including container start/restart and deployment of a new image), after a database schema migration and after an import (SPR-001). A start means a new launch of the process, not opening another page.
2. Until the check passes, `app_state.isReady` is false (DAT-017): financial writes, the tick and ordinary changes are not permitted, reads show the "Checking data" (cs: "Kontroluji data") mode and nothing is presented as verified.
3. Ordinary operation in the same running process does not repeat the check; every write is validated on its own under DAT-010. The check does not replace the settlement of due cycles (TIM-002).
4. A failed check leads to the read-only state of DAT-014. An incomplete check (interrupted process, read error) is not proof of damage; the bank stays unverified and writes stay blocked until a check completes.

### DAT-013 — Ledger order and the startup check

1. Every posted operation has an immutable positive sequence number `operationSequence`, assigned by the common write path and greater than all earlier numbers. Numbers are unique but need not be continuous. Export and import preserve them.
2. The order of the ledger is `operationSequence`, never timestamps (TIM-010 point 2 guards a clock set back).
3. Invariants are enforced when writing: database constraints (UNIQUE, foreign keys, `CHECK`) and the service layer validate every operation as a whole under DAT-010, so the history cannot contain a state that a write would have refused. Balances and metrics are not stored; they are `SUM` over items.
4. The startup check is deliberately cheap and does not replay history. It verifies: (a) database integrity (`PRAGMA foreign_key_check`, uniqueness of identifiers and sequence numbers); (b) the balance of every envelope is within 0 to `MAX_MONEY_HALERS` (DAT-015); (c) every transfer has exactly two sides with opposite deltas; (d) every `INTEREST` item belongs to a completed cycle and there is at most one per envelope and cycle (TIM-003).
5. Historical amounts are never re-evaluated by today's rates or matching rules, the check rewrites nothing and creates no movement. Sums must not overflow; an unrepresentable value is a validation problem.
6. A successful check confirms internal consistency, not the truthfulness of history or protection against deliberate forgery.
7. Full domain validation is a separate, complete check of a whole bank's data. It runs on every import candidate (SPR-001 point 2) and on the snapshot of every export before the file is offered (SPR-003); it does not run at startup. It replays the ledger in `operationSequence` order and verifies everything of point 4 plus: no envelope balance is negative or above `MAX_MONEY_HALERS` after any operation; every cycle row's `interestHalers` and `carryAfter` follow from its stored base, rate and the previous remainder of the same envelope (TIM-024 point 4); every deposit's matching outcome, its `MATCHING` item and the rule's drawdown agree (OPR-016, OPR-017); and the structural, identity and link rules of SCH-001 to SCH-005. On the live bank the same rules are enforced at write time (point 3) and covered by tests. A failed validation rejects the candidate or the export; it does not mark the current bank as damaged.

### DAT-014 — Read-only mode for an inconsistent ledger

1. If the startup check finds an inconsistency in the ledger itself, the application enters read-only mode. It stops ordinary changes to domain data, all new financial operations, and automatic settlement. In this mode, a history error cannot be remedied with new correction operations.
2. Available history and readable stored values may remain displayed, but must be clearly marked as "Unverified data" (cs: "Neověřená data"). The application must not present any such balance or metric as a verified state, nor replace a missing value with an invented zero balance.
3. The application displays a comprehensible description of the problem and available diagnostic details. Without an explicitly confirmed restore process, it must not delete corrupted items, supplement presumed counterparts of transfers, regroup history, or automatically reset the database.
4. No export is offered while the bank is inconsistent or unverified (SPR-003 point 6). The parent can import another backup (SPR-001), or the operator can restore a server snapshot or a host backup (SPR-001 point 5, SPR-011 point 6).
5. The mere confirmation by the parent that they acknowledge the error must not permit financial writes. Leaving read-only mode requires a new successful startup check of operational data, for example after a controlled restore from a consistent backup.
6. If the data are not readable at all, displaying history cannot be promised. In such a case the application displays the available information about the error and the restore options, not a fictional financial overview.
7. An incomplete check, for example due to a process interruption or a read error, is by itself not proof of a logical inconsistency in history. The data, however, remain unverified and financial writes are not permitted until the check is successfully completed. The error-states block specifies detailed repetition after operational errors.

### DAT-015 — Money range

1. Money values are integers in halers (Python `int`, SQLite `INTEGER`). The product maximum is `MAX_MONEY_HALERS = 9 999 999 999` (99 999 999,99 Kč) inclusive; one haler more is outside the range.
2. The maximum applies to entered amounts, target amounts, simulator inputs, amounts of single ledger items (in absolute value) and to the balance of every envelope, which must always be in 0 to `MAX_MONEY_HALERS`. Specific rules on positivity or zero are in the rules of the individual actions.
3. There is no separate limit on metrics, on sums over several envelopes or on child totals; they are sums that cannot realistically approach the integer range, and they are computed without overflow.
4. A financial operation is validated as a whole: if any resulting envelope balance would leave the range, the entire operation is rejected without any ledger item or budget change. Interest is the one exception: it is clamped to the headroom and marked `capped` (TIM-023).
5. Calculations use exact integers; an out-of-range value is rejected with an explanation and never clipped to zero or to the maximum. The same applies in simulation, where a numeric limit is distinguished from a successful result.
6. Rejecting a new request for exceeding a limit is not damage of the stored ledger.

### DAT-016 — Physical tables, indexes, and transaction boundaries (Django/SQLite)

1. The authoritative persistent data of the operational SQLite database are stored in the tables `profiles`, `envelopes`, `operations`, `items`, `completed_cycles` (+ their `rows` in the separate table `completed_cycle_rows`), `matching_rules` and `bank_configuration` (including the schedule and `next_cycle`). Their content corresponds to the portable shapes in SCH-005 and to the bases in TIM-017, TIM-024 and OPR-017; mandatory history must not be silently omitted from them. The Django authentication tables (users, sessions) are not domain data of the bank and are not transferred into an ordinary backup (SPR-011).
2. There are no projection tables: balances, metrics and matching drawdown are `SUM` queries over `items` (DAT-001 point 4).
3. Mandatory UNIQUE constraints: `operations(operation_id)`, `operations(operation_sequence)`, `items(item_id)`, `profiles(id)`, `envelopes(id)`, `matching_rules(matching_id)`, `completed_cycles(cycle_id)`, `request_results(request_id)`. Mandatory indexes: `items(operation_id)`, `items(envelope_id)`, `items(cycle_id)` (only for `INTEREST`), `items(matching_id)` and `items(source_deposit_item_id)` (only for `MATCHING`), `envelopes(profile_id)`. A UNIQUE violation is resolved by looking up the original success according to DAT-010 point 11, TIM-017 point 8, TIM-018 point 2, and OPR-028 point 3, never by a replacement operation with a new ID.
4. Foreign keys must not use cascading deletion or rewriting: the links `items.operation_id → operations.operation_id`, `items.cycle_id → completed_cycles.cycle_id`, `envelopes.profile_id → profiles.id`, `items.child_id → profiles.id`, `items.envelope_id → envelopes.id`, and `matching_rules.envelope_id → envelopes.id` are `on_delete=PROTECT` in the Django models (RESTRICT semantics); deletion of history or of profiles/envelopes in normal operation is prohibited according to DAT-002, OPR-024, and OPR-026. The connection to SQLite must have enforced foreign keys (`PRAGMA foreign_keys=ON`); the database runs in WAL mode.
5. Every atomic range according to section 0.2 is exactly one Django transaction (`transaction.atomic()`) of the serialized write path: a financial operation (DAT-010 point 4), a cycle + any operation `interest:<cycleId>` + `completed_cycle_rows` + advancing `nextCycle` (TIM-003 point 4; TIM-017 point 6; TIM-024 point 8) including a zero cycle without an operation, and an ordinary change with its request result (OPR-028 point 4). Advancing `nextCycle` alone without completing the cycle, inserting `INTEREST` alone without a completed cycle, and a partial transfer with only one `TRANSFER` side are prohibited; final validation in the same transaction verifies the completeness of the transfer (both sides) and the `INTEREST`/`MATCHING` links.
6. Final validation of every transaction re-verifies permissibility, the DAT-015 limits, and agreement of the request token (DAT-017 point 4). Waiting for the parent's confirmation and external I/O (loading an uploaded backup, writing a ZIP, downloading an export by the browser) must not hold a transaction open; loading and verifying the file precedes the switch transaction.

### DAT-017 — Serialized write path, readiness and local context (Django/SQLite)

1. All domain writes (web requests and the server tick) go through a single serialized domain path `DomainWriteGateway` in the plain-Python service layer. The serialization property is normative (only one write operation at a time, reading-validation-writing without interleaving another write within a single server process); the concrete mechanism (for example a process lock of the gateway in a single worker process) is an implementation choice while preserving this guarantee. Direct writing of balances, the ledger, the plan or references outside this path is prohibited.
2. The operational database permanently stores the `app_state` table with exactly one row: `isReady` (boolean), `schemaVersion` and `tokenKey` (a random secret for signing request tokens, TIM-018; replaced on import and on deletion of the bank). `isReady=false` means an unverified state without the right to write.
3. Starting the server process (including container start) sets `isReady=false` and performs the startup check according to DAT-012 to DAT-014 and tick reconciliation; only then does it set `isReady=true`. Ordinary request handling in the same process does not change `isReady` and does not trigger a new traversal of the ledger; due cycles continue to be posted according to TIM-002. Before every domain write, the tick and a web request verify `isReady=true`; the tick must not bypass the check or concurrently write to the checked data.
4. Each final domain write verifies the request token in the same transaction under TIM-018 point 3: a token with an invalid signature, for another form or too old is rejected without changing data, a token with a stored result returns that result, and only a valid unused token is executed. Form validation or an old database connection does not replace this check. Historical successes (DAT-010) remain traceable without a new write.
5. The `app_state` table and the `request_results` table (TIM-018) do not belong to an ordinary backup; `isReady` and `tokenKey` are not transferred according to SPR-010, SPR-022 and SPR-011.

### Acceptance examples confirmed so far

- **Correction of a withdrawal:** A withdrawal of 100 Kč was entered instead of 60 Kč. Correction `d = +4 000` halers with category "withdrawals" (cs: "výběry") increases the balance by 40 Kč and decreases the withdrawals metric by 40 Kč. The original withdrawal remains unchanged in history.
- **Reduction of an incorrect bonus:** A parental bonus of 500 Kč was entered instead of 400 Kč. With a sufficient balance, a correction `d = -10 000` halers with category "bonuses" (cs: "bonusy") decreases the balance and the bonuses metric by 100 Kč.
- **Unclassified correction:** A correction `d = +5 000` halers with category "none" (cs: "žádná") increases the balance by 50 Kč. The four main metrics and net internal transfers remain unchanged; the sum of unclassified corrections increases by 50 Kč.
- **Renaming:** A deposit into the envelope "Lego" will remain marked in history with the historical name "Lego" even after renaming the envelope to "Bike". Its envelope identifier will not change.
- **Reconstruction:** A historical `INTEREST` item of 10 Kč at a rate of 1 % contributes 10 Kč in reconstruction even when the current rate is 2 %.
- **A metric may become negative:** The envelope has bonuses of 1 000 Kč, own deposits of 0 Kč and a balance of 1 000 Kč. A correction `d = -10 000` halers with category "own deposits" (cs: "vlastní vklady") is admissible: the balance falls to 900 Kč and own deposits to -100 Kč. Only the balance is checked for non-negativity (DAT-006 point 2).
- **Interrupted transfer:** A transfer of 300 Kč from A to B must not, after an error, leave only a deduction in the source envelope. After reloading the database, either both transfer items and the corresponding balances are stored, or none of these changes.
- **Repeat of a successful request:** After a successful child's deposit of 500 Kč with matching of 500 Kč, the unchanged request is repeated with the same ID. The result of the original operation is returned; the balance does not increase by another 1 000 Kč and the matching budget is not decreased again. The same rule applies even if the matching has meanwhile expired.
- **Two genuine deposits:** The parent separately confirms two deposits of 100 Kč each into the same envelope. The requests have different IDs and both are executed if they meet current conditions. Equality of their amounts is not a duplicate request.
- **Expiry of matching during confirmation:** The parent sees the summary "deposit 500 Kč + matching 500 Kč" (cs: "vklad 500 Kč + matching 500 Kč"), but at final validation the matching is no longer valid. No deposit, bonus or budget draw arises. The application will offer a new summary "deposit 500 Kč, bonus 0 Kč" (cs: "vklad 500 Kč, bonus 0 Kč"); it will store it only after new confirmation and successful final validation.
- **Server start via tick:** The application process is not running and starts on container/server start. Before the first financial write, the startup check (DAT-013 point 4) takes place. Any concurrent opening of the UI will not permit a write before completion of the same initial check.
- **Another page in the same process:** The browser loads another page in the same running process and with the same already checked data. Loading alone does not trigger a new traversal of the whole ledger. The obligation to verify any due interest cycles is unaffected.
- **Replacement of data at runtime:** After a successful check of the original database, the parent starts importing another backup. The new data cannot be declared verified based on the result of the check of the original database.
- **Masked prohibited intermediate state:** The history of an import candidate contains an own deposit of 100 Kč, then a withdrawal of 200 Kč and finally a bonus of 200 Kč. The final balance is 100 Kč, but full domain validation (DAT-013 point 7) rejects the candidate because of a balance of -100 Kč after the withdrawal; the current bank is unchanged. In the live bank such a history cannot arise, because the withdrawal would have been refused.
- **Order independent of the clocks:** An operation with sequence number 10 has time 18:10 and the following operation with number 11 has time 17:10 after a change of the system clocks. Reconstruction will use the order 10, 11. The timestamps alone are not a reason to swap items or proof of financial inconsistency.
- **Gap in sequence numbers:** Between existing operations with numbers 10 and 12 there is no operation 11. If the other checks pass, the gap alone will not cause transition to read-only mode.
- **Missing counterparty of a transfer:** The data are readable, but the transfer contains only a deduction from the source envelope. The application will not automatically complete it or delete it; it will block ordinary writes and interest accrual, mark the available data as unverified and offer import of a backup or the operator's restore of a snapshot.
- **Interrupted check:** During the initial check, the application process is terminated. The check is not considered successful. On a new start, the check takes place again.
- **Exact monetary maximum:** If other rules are satisfied, an amount of 99 999 999,99 Kč can be worked with. An amount of 100 000 000,00 Kč is out of range and must not be silently changed to the maximum.
- **The family has no common monetary ceiling:** Two children each have a balance of 60 000 000 Kč. The family total of 120 000 000 Kč is not a breach; the maximum applies to each envelope balance (DAT-015).
- **Crash during plan advancement:** During completion of cycle T an interruption occurs. After restart, either the completed cycle T, all its financial impacts and the advanced next cycle are stored, or cycle T remains incomplete as the next cycle without these impacts. No advanced plan without completion and no completion without advancement arises; repetition of `interest:T` will be traced without a substitute operation.
- **Concurrency of UI and server tick on the same cycle:** UI and tick simultaneously process cycle T with the same `cycleId` and `operationId = interest:T`. Exactly one attempt completes the cycle; the other, after a UNIQUE violation, traces the original result and posts nothing.
- **Rejection of an old form after import:** A deposit prepared before import is rejected after a successful import, because import replaced the token key (TIM-018 point 6), even if it is substantively permissible. The parent starts a new action.
- **A loan is rejected in full:** The envelope has 1 000 Kč. A withdrawal of 1 500 Kč is rejected in full with the text "available balance 1 000 Kč, requested 1 500 Kč. Nothing was saved. Loans are not supported." (cs: "dostupný zůstatek 1 000 Kč, požadováno 1 500 Kč. Nic se neuložilo. Půjčky nejsou podporovány.") No negative balance or partial withdrawal of 1 000 Kč arises.
- **Unclassified correction fits in the identity:** Deposits 1 000, bonuses 0, interest 10, withdrawals 0, transfers 0, unclassified +50 → balance 1 060 Kč. The detail shows all 6 rows including "Unclassified corrections (total): +50 Kč" (cs: "Nezařazené korekce (součet): +50 Kč"); the total fits the balance.

## 2. Interest engine, time and determinism

Normative are TIM-001 to TIM-026 below; the workflow and open points are governed by `revision-status.md` (guardrail and handover in §7).

### TIM-001 — Fixed time zone of the family bank

1. The family bank uses one stored time zone `bankZoneId`, common to all child profiles and envelopes. At first setup the parent selects the zone in the wizard, pre-selected from the zone detected in the container (section 5, first-setup passage); it is stored only on confirmation (SPR-030).
2. The time zone identifier is stored, for example `Europe/Prague`, not only the current numeric offset from UTC. The settlement day and local time are evaluated according to the stored zone.
3. A later automatic or manual change of the server system time zone does not change `bankZoneId`. Travel therefore by itself does not shift the bank calendar or create a new interest cycle.
4. Daylight saving time is governed by the rules of the stored time zone. Bank time is not a fixed UTC offset; settlement at the set local time may have a different UTC instant in different parts of the year. TIM-005 handles a non-existent local time and TIM-006 an ambiguous local time.
5. Export and import preserve `bankZoneId`. A restore on a server/device with a different system zone must not replace the stored bank zone with the current zone of the new device.
6. TIM-008 allows a parental change of the bank zone in the MVP. TIM-009 determines the effectiveness of a change of zone, day or settlement time; automatic adoption of system zone changes remains prohibited.

### TIM-002 — Due cycles take precedence over a new change

1. The server tick (TIM-021) is not the source of truth about whether settlement has occurred. It is one of the triggers of the shared domain mechanism, which compares planned cycles with the current time and the permanently stored records of their processing.
2. On application start or opening, due cycles are verified. Before any financial write, the consistency-check requirements according to DAT-012 to DAT-014 must also be met. Opening a page can thus trigger posting without a new full traversal of the ledger.
3. Before each new financial operation and before an ordinary parental non-financial change to the bank domain according to OPR-028, all cycles not yet completed whose planned instant is less than or equal to the instant of the change being made are processed first. This includes changes of rates, schedule, profiles, envelopes and matching. The rule applies even with the application continuously open and with a delayed server tick. A numerical limit does not stop settlement (TIM-023).
4. Due cycles are processed from oldest to newest according to the state and rules so far, i.e. before a new user change is made. Interest successfully posted in one cycle is part of the balance for the following cycle; weekly compounding and rounding in each individual cycle are preserved.
5. Only after successful posting is the new user operation or settings change verified again and, if applicable, carried out. If settlement fails, a new ordinary change must not overtake an unprocessed due cycle. Operational errors are handled under TIM-021 point 5 and DAT-014.
6. An ordinary change of rate or schedule does not affect cycles that were already due before that change. Even a change made exactly at the planned instant must not overtake a cycle due at the same instant.
7. Posting and a subsequent parental operation are distinct domain acts. Cancellation or rejection of a parental operation does not reverse interest cycles already successfully completed. Each successfully completed cycle remains stored and a repeated attempt continues with only the cycles not yet completed.
8. Multiple triggers, for example a tick and a simultaneous user action, use the same write coordination and the same cycle records. They must not independently post interest for the same cycle.

### TIM-003 — Cycle record and zero interest

1. Each processed interest cycle has its own permanently stored record with a stable unique `cycleId`, planned instant, actual processing time and information about completion. The cycle record is distinct from the financial operation and its ledger items.
2. An `INTEREST` item arises only if the resulting weekly interest of the given envelope after the carried remainder is greater than zero. A zero balance, a rate of 0 % or a result below one haler does not create a zero financial item.
3. For one envelope at most one `INTEREST` item arises in one cycle. Each such item is linked to its `cycleId`. Positive interest of multiple envelopes of the same cycle forms items of one interest financial operation.
4. Completion of a cycle is stored atomically with all its possible interest items. There must be no completed cycle with only partially stored interest, nor interest without a corresponding completed cycle. The records must allow mutual verification of related items and the completed cycle.
5. If all calculated interest is zero or the cycle has no envelope to accrue interest on, its completion is stored even without a financial operation. No empty financial operation or artificial ledger sequence number is created only because of a zero cycle.
6. Before new processing it is always verified whether the given cycle has already been completed. Its completion must not be inferred only from the last `INTEREST` item; zero cycles have no such item. Repeating a completed cycle does not increase balances or recreate interest, even if the balance or rate has meanwhile changed.
7. Export and import preserve cycle identity, their completion and links to the ledger. Cycle records serve to determine the course of settlement, not as a substitute source of the financial balance.
8. The original NFR4.3 is clarified: each missed cycle is processed and recorded separately; for each envelope with positive interest a separate `INTEREST` item of the relevant cycle arises. Multiple weeks are not merged into one interest item. For zero interest no financial item arises.

### TIM-004 — Planned instant and actual posting

1. Interest-cycle records distinguish the planned instant `scheduledFor` and the actual processing time `actualProcessedAtUtcMs`. The planned instant is a concrete UTC instant determined from the bank schedule and zone, not a bare local date and time. A completed cycle stores only these instants (TIM-024 point 1); its local time is displayed by converting `scheduledFor` in the bank zone, and a later change of bank zone does not alter the stored instant.
2. Each positive interest item stores its `cycleId` (the planned instant) and belongs to the operation `interest:<cycleId>`, whose `postedAtUtcMs` is the actual posting time. In delayed settlement the planned instant may be in the past, but the actual posting time corresponds to the processing just being carried out.
3. When posting several weeks, cycles have different planned instants even if they are actually processed shortly after one another. History must not lose the information about which cycle the individual interest was credited for.
4. The prohibition on manually inserting operations into the past remains in force. Storing a historical planned instant for automatically posted interest is not manual retroactive posting nor a reason to move the item between earlier operations.
5. Reconstruction of financial state continues to use `operationSequence` according to DAT-013 and the recorded impacts. The planned instant of a cycle is not a substitute for the order of actual posting in the ledger.

### TIM-005 — Non-existent local time when clocks move forward

1. If the configured local instant of a cycle does not exist in the stored bank zone because of moving clocks forward, this instant is shifted by the actual length of the resulting time gap. The first valid time after the gap is not automatically chosen.
2. The length of the gap is obtained from the rules of the stored time zone. It must not be hard-set to one hour; time zones may also have a different shift length.
3. The substitute local instant determined this way is converted to a concrete instant `scheduledFor`. The stored next cycle also keeps the originally requested local date and time (`requestedLocalDate`, `requestedLocalTime`, SCH-005 point 14), so the shift is explainable before the cycle is settled.
4. The substitute instant still belongs to the same one cycle. A time gap is not a reason to skip interest, create a second cycle or re-post.
5. The following week is planned according to the original calendar schedule and configured local time, not according to the shifted substitute time or the actual server-tick start time. A one-off shift therefore does not derail subsequent weeks.

### TIM-006 — Ambiguous local time when clocks move backward

1. If the configured local instant in the stored bank zone corresponds to more than one valid instant because of moving clocks backward, the chronologically first occurrence is used, i.e. the earliest corresponding instant.
2. The cycle has only this one `scheduledFor`. A later occurrence of the same local date and time does not represent another cycle or a new entitlement to interest. All triggers use the same cycle identity and completion records according to TIM-003.
3. In the `Europe/Prague` zone, at the autumn repetition of 02:30 the first occurrence with offset UTC+02:00 is used, not the second with offset UTC+01:00.
4. The set local time of subsequent weeks does not change. Even in delayed posting, another occurrence must not be used or a second cycle created for the same calendar instant.
5. Repetition of local time in an ordinary change from summer to winter time is not by itself a return of the system UTC time. It must not automatically be confused with moving the system clocks back, whose basic handling is determined by TIM-010.

### TIM-007 — Start of the calendar and first short period

1. The settlement calendar of a new bank begins with storing its first complete settlement setting. The application preserves the instant the calendar was activated; it does not create interest cycles for the period before this calendar existed.
2. The first planned cycle of a new bank is the nearest instant of the configured weekly schedule whose concrete instant `scheduledFor` is strictly later than calendar activation. When comparing, the bank-zone rules and handling of non-existent or ambiguous times according to TIM-005 and TIM-006 are already taken into account.
3. A new envelope participates for the first time in the nearest common settlement instant after its creation. It has no minimum seven-day waiting period nor its own anniversary weekly schedule.
4. Even the first short period uses the full configured weekly rate on the entire envelope balance. Interest is not shortened according to the number of minutes, hours or days since the envelope was created or since individual deposits. The rule derives from the original FR4.2 and FR4.4 and applies also to a deposit just before the instant.
5. When an envelope is created exactly at the instant of an existing cycle, the priority of posting according to TIM-002 applies: a cycle already due is completed before the new envelope is created. The new envelope participates only in the next future instant, not in a cycle already completed.
6. Weekly repetition derives from the calendar day and local time in the bank zone. It is not planned by adding the same 168 hours to actual posting; with seasonal time changes the actual interval between regular instants may be shorter or longer.
7. Importing a backup is not the founding of a new bank nor a new calendar activation. It preserves the stored calendar and cycle records; it must not restart them according to the installation or import date in a new server installation.

### TIM-008 — Parental change of bank time zone in the MVP

1. The MVP allows the parent to deliberately change the stored bank time zone. This is a parental action requiring the same verification as other administrative setting changes.
2. The target zone is explicitly selected and confirmed by the parent. A change of the server (Pi) system zone must not trigger it by itself, even if the system and bank zones differ.
3. Before making the change, all due cycles are first completed according to TIM-002 according to the existing bank zone and schedule. A zone change must not be used to rewrite the conditions of a cycle already due.
4. Completed cycles, their planned instants and related ledger items remain unchanged. A zone change by itself is not a reason for a corrective operation, recalculation of already earned interest or repetition of a completed cycle.
5. The new zone may concern only the future schedule. TIM-009 determines the instant of transition and the first instant according to the new schedule.

### TIM-009 — Immediate effectiveness of a change to the future schedule

1. After verification, the parent may change the settlement day, local time or bank zone. Before the change itself, all cycles due so far are first completed according to TIM-002 according to the existing schedule.
2. After successful confirmation and storage, the new schedule applies immediately to future instants. The first instant of the new schedule is the nearest corresponding instant `scheduledFor` strictly later than the instant the change takes effect, taking into account the bank zone and TIM-005 to TIM-006. The new schedule must not retroactively create additional interest for an instant already past.
3. The original, still future instant is neither reserved nor left for additional settlement. It is replaced by the new future plan. Completed cycles and the related ledger are not thereby changed; this is not a cancellation of already posted interest.
4. The first interval after the change may be shorter or longer than an ordinary week. The full rate on the current balance is used without proportional shortening, without a minimum seven-day interval and without compensatory interest for replaced future instants. The parent is responsible for the frequency of deliberate parental changes; the application introduces no hidden limit on the number of interest payments in seven days.
5. The confirmation summary of the change shows the original and new nearest instant including the relevant time zones and warns of any shortening or lengthening of the transition interval and of application of the full rate. If at final verification the confirmed new nearest instant changes, the application offers an updated summary and requests new confirmation. It must not, without warning, shift the promised first instant, for example by another week because of a delay in confirmation.
6. Switching the setting and replacing the future plan are atomic and use shared write coordination. A tick run started before the change must not, after a successful change, post the replaced original future instant; it must proceed from the currently valid plan and cycle records.
7. Storing the same day, local time and zone is not a real schedule change. It does not change the identity of an already validly planned cycle nor restart the weekly calendar. The obligation to verify due cycles first is unaffected.
8. Repeated processing of the same confirmed change request must not create additional new plans or carry out the already realized change again. TIM-017 determines the identity of cycles and TIM-018 the request tokens.
9. The rule must not be used to repeat already completed cycles when the system time moves backward. TIM-010 point 2 sets the protective boundary of completed instants; it also limits the first instant of the new schedule.

### TIM-010 — Server clock and settlement guard

1. The only time source is the server's system clock (UTC), kept correct by the host's NTP, which is the operator's responsibility (SPR-011 point 6). The browser's clock is irrelevant. The application does not detect, block on, or ask the parent to accept clock errors; there is no stored time reference, no monotonic anchor and no time acceptance action.
2. Protective boundary: a cycle is settled only when its `scheduledFor` is at or before the current time and strictly after the latest `scheduledFor` of all completed cycles of the bank, zero-interest cycles included. The boundary is derived from the completed-cycle records, not from the last `INTEREST` item, and cannot be bypassed by a new `cycleId`, a change of day, time or zone, a new envelope or a correction. If the clock is set back, no new interest arises until the clock passes the boundary again; deposits, withdrawals and other writes continue to work, and completed cycles are never repeated or reversed.
3. Clock warning (non-blocking): if the current time is more than 5 minutes behind the latest recorded `postedAtUtcMs`/`actualProcessedAtUtcMs`, a banner says that the server clock is behind the last entry and interest waits until it is corrected. It blocks nothing and needs no confirmation. A clock that runs ahead cannot be detected and is not guarded against; an early cycle is settled like any other.
4. Due cycles after any downtime (Pi off, container stopped, restart) are settled automatically in order from the oldest, each with its own completion record and weekly compounding (TIM-002, TIM-003). There is no batch size that requires parental confirmation; the summary banner (section 7/3) reports the total.
5. On a real schedule change (TIM-009) the first instant is the nearest instant of the new schedule strictly after the instant of the change and strictly after the boundary of point 2.
6. Import is not a time event: it keeps the imported calendar and cycle records, and the boundary comes from the imported completed cycles (TIM-007/7).
7. This provision does not change the ledger, completed cycles or consistency checks; it does not remove any other independent reason for refusing writes (DAT-014).

### TIM-011 to TIM-016 — Removed

The tolerance and detection of clock returns, automatic removal and acceptance of earlier time, confirmation of a batch of five due cycles, forward-jump suspension and permanent batch consent are removed from the web version (they protected against a phone clock being changed on the device). The boundary of completed instants is TIM-010 point 2; the identifiers TIM-011 to TIM-016 are not reused.

### TIM-017 — Schedule, cycle identity and permanent next cycle

1. The schedule is the bank zone, the settlement day and the local time, stored as the current configuration. There are no schedule revisions; completed cycles keep their own stored instant, so a later change does not alter history.
2. Storing the same zone, day and local time changes nothing. A change of interest rate is not a schedule change. The obligation to process due cycles with priority is unaffected.
3. The stable identity of a cycle is `cycleId` = the decimal writing of its `scheduledFor` (Unix UTC milliseconds). Cycles are strictly increasing in time, so the identity is unique. On preview, repetition or a new start of the server tick, the same instant gives the same `cycleId`.
4. Cycles correspond to weekly calendar instants from the first one. The requested local instant of the following week is derived calendrically, not by adding 168 hours to the actual start or to the shifted substitute time. Handling of gaps and ambiguities according to TIM-005 and TIM-006 and selection of the first instant according to TIM-007 and TIM-009 also apply.
5. The application permanently stores the nearest still incomplete cycle (`next_cycle`): its identity, requested local instant and concrete `scheduledFor` with the relevant zone and offset. This cycle may already be due; it is not only the nearest instant lying in the future. A working preview of subsequent weeks must not by itself move this pointer or complete cycles.
6. On a real change of zone, day or local time, after posting of due cycles according to TIM-002, the `next_cycle` is recomputed from the new setting as the first instant strictly after the moment of the change, atomically with saving the setting. A stale trigger reloads the current state; a reference to the original instant does not authorize it to post.
7. Positive interest of a cycle forms a single financial operation with deterministic `operationId = interest:<cycleId>`. The prefix `interest:` is reserved for automatic interest operations. On repetition, the original completion and possible operation are traced, including resolution after a UNIQUE-constraint violation without a substitute operation. A cycle without positive interest creates no financial operation, empty items or ledger sequence number.
8. Export and import preserve cycle identities, completions and the valid next cycle; this is not a new calendar. TIM-018 determines request tokens and TIM-020 the response to an update of zone rules.

### TIM-018 — Idempotence of requests (one mechanism for all writes)

1. Every write form carries a one-time request token created when the form is rendered: a fresh UUID v4 signed by the server with a timestamp and the form kind (Django `signing.TimestampSigner`), keyed by `app_state.tokenKey` (DAT-017 point 2). For a financial operation the token's UUID becomes the `operationId` (DAT-010); an interest cycle needs no token, its identity is the deterministic `cycleId` (TIM-017); for every other write (activation, schedule change, profile, envelope, rate, matching, archive, restore) the UUID and its successful result are stored in a server-local table `request_results` with `UNIQUE(requestId)`. Only successes are stored; issued tokens are not.
2. The token and its result are stored in the same transaction as the change. Repeating a request with a stored result returns that result without a new change and before any re-evaluation of today's configuration. A UNIQUE violation is resolved by looking up the original success, never by a replacement request with a new token.
3. On submit the server first verifies the token: an invalid signature, another form kind, an age above 30 days or a token signed with an earlier `tokenKey` is rejected without a data change. A valid token whose UUID has a stored result (or is a posted `operationId`) returns that result. Otherwise the request is executed. The UI cannot produce "the same token with a different input"; if it arrives anyway on the same form kind, the original result is returned and the new input is not applied.
4. Returning a stored result does not mean the original configuration is still current: repeating an old schedule change does not return the bank from a newer schedule to the old one.
5. `request_results` is a local operational table: it is not part of the ledger, not exported and not imported (SPR-010). Entries may be removed after 30 days, because older tokens are rejected (point 3). An unfinished request is never presented as successful. No audit of unsuccessful attempts and no event sourcing are required.
6. An import empties `request_results` and replaces `tokenKey` (SPR-001 point 4), so every token issued before the import fails verification; the parent starts a new action over the current state. Deletion of the whole bank does the same (SPR-032).

### TIM-019 — Removed

The stored time reference (`timeReferenceId`, `anchorUtc`, `maxAcceptedUtc`, `knownBlock`) and the time context of consent are removed together with TIM-011 to TIM-016; the identifier is not reused.

### TIM-020 — Preservation of binding instants on updating zone rules

1. Updating the time-zone rules database does not change the concrete `scheduledFor` of the permanently stored nearest incomplete cycle (TIM-017 point 5) nor the stored instants of completed cycles. A stored instant stays at its UTC value even if new rules would convert the same local time differently, and its due status follows the stored `scheduledFor`.
2. Further cycles are derived from the calendar anchoring of the schedule and the original local time under the currently available rules of the stored bank zone (TIM-017 point 4), not from the local time to which a frozen instant happens to convert.
3. If a one-off difference arises between the stored next cycle and the set local time, the UI shows the requested local time with the stored offset and the current local equivalent of the stored instant, and does not present them as the same local time.

### TIM-021 — Server tick as a settlement trigger

1. The MVP uses a single server process with exactly one worker (server tick). In this process a tick runs in the background approximately every minute, plus a run at process start and a check of due cycles before every domain write according to TIM-002. The tick is common to the family bank, not a separate source of cycles for each envelope. Deployment with multiple worker processes or server replicas is not supported in the MVP, because serialization of the write path (DAT-017) and the tick are bound to a single process.
2. The tick always loads the current valid plan, cycle completions and readiness state from the database. It uses the same domain mechanism and coordination as web requests. Input `cycleId` or instant captured at the start of a tick run may be stale and by themselves do not authorize a financial write. The identity of a tick run is not the identity of an interest cycle.
5. The tick reports transient operational errors to the operational log and safely repeats them at the next tick (approximately one minute later) while preserving identity and idempotence of domain requests. An unsuccessful attempt must not be presented as completed settlement. Failure of the tick after cycle completion does not reverse its financial impacts; the next tick or process start continues according to the database.
6. An inconsistent ledger or another known blocking requiring resolution is not a reason to repeat a financial attempt. The tick respects stored state, writes only a diagnostic log and does not permit writes. The periodic check by itself does not remove blocking.
9. Push notifications are not in the MVP. Cycle completions and blockings are reflected in a banner on next opening of the application according to part II, section 7; without an open browser no message is delivered and the application does not promise that.
10. The MVP requires neither precise alarms nor a separate scheduler process. It introduces no guarantee of exact posting time; tick delay on the order of minutes and Pi shutdown time are acknowledged limitations. On opening the application and before each new operation TIM-002 continues to apply.

### TIM-022 — Exact rate and shared function for weekly interest

1. The interest rate is stored as the integer `rateUnits`, quoted in one bank-wide period `ratePeriod` ∈ {`week`, `month`, `year`}. The parent chooses the period once in the first-setup wizard (default `week`); it applies to the global rate, every individual rate and the simulator, and is fixed after activation in the MVP (changing it requires a separate decision and specification change). One unit corresponds to 0.01 percentage point of the quoted period; for example, 1 % per week is 100 units and 1.25 % per month is 125 units. Interest is still credited once per weekly cycle; the quoted rate is a nominal rate converted to a weekly share exactly as in point 4 (a month counts as 52/12 weeks, a year as 52 weeks). No compounding equivalence is applied: 12 % per year is 12/52 % credited per week, and the effective annual yield is therefore higher.
2. The permitted range is `0 <= rateUnits <= 10 000` for `week` (0–100 % per week), `<= 40 000` for `month` (0–400 % per month) and `<= 520 000` for `year` (0–5 200 % per year); the limits are equal to 100 % per week. The same range and precision apply to the global rate, the individual envelope rate and the simulator rate. An individual 0 % is a valid value, not a designation of inheritance of the global rate.
3. A value that cannot be expressed exactly in these units is invalid and must not be silently rounded to a supported rate on entry or import. A value outside the range must not be clipped to the minimum or maximum. The specific format of text inputs and their normalization will be unified in the validation block.
4. Let `B` be the non-negative base of an envelope in halers, `U` the valid rate units and (`N`, `D`) = (1, 10 000) for `week`, (3, 130 000) for `month` (= 12/52 of the monthly rate) and (1, 520 000) for `year`. Each envelope carries an unpaid sub-haler remainder `carry`, an integer with `0 <= carry < D`, initially 0. The interest of one weekly cycle is `floor((B * U * N + carry) / D)` whole halers and the new remainder is `(B * U * N + carry) mod D`. The remainder is therefore never lost: it is paid out in a later cycle once it adds up to a whole haler. All arithmetic is exact integer arithmetic; it must not overflow nor use a floating-point number. The remainder belongs to the envelope and is not changed by a change of rate (`D` is fixed with the period). It is stored in the cycle breakdown (`carryAfter`, TIM-024); the remainder before a cycle is `carryAfter` of the latest earlier row of the same envelope, otherwise 0.
5. The settlement engine and all simulator variants must use the same pure domain function for calculating one weekly interest, with identical validation and rounding rules. Two independent similar implementations are not sufficient. This makes the original FR6.5 more precise, from a recommendation to a mandatory contract.
6. Interest is calculated after each week and added for the following week. A monthly or yearly quoted rate gives a smaller weekly share, but nothing is lost: at 1 % per year on 400 Kč (40 000 halers) the exact weekly share is 40 000 × 100 / 520 000 = 7.69 halers, so the cycles pay 7, 8, 8, 7, … halers with the remainder carried over. The simulator uses the same function with the same remainder. A zero result is not written in the ledger under TIM-003 but its row (with `carryAfter`) is stored in the breakdown. The function itself does not create a ledger entry nor change cycle status; it is also used for a non-binding preview.
7. The exact representation of the rate and its ceiling do not replace the check of the limit on the resulting envelope balance. Admissibility of storing all financial impacts is verified atomically under DAT-010 and monetary limits are set by DAT-015. TIM-023 limits interest at a numerical limit.
8. The ranges above remain unchanged and no cooldown or limit on the number of changes is introduced. The confirmation summary when storing an effective rate whose weekly equivalent (rate converted by point 4) lies outside 0.1–5 % per week warns (does not block) with the effective annual yield `(1 + w)^52 − 1` of the weekly equivalent `w` ("1 % per week ≈ 68 % per year" (cs: "1 % týdně ≈ 68 % ročně")), always showing the rate in the bank's quoted period; when increasing the rate ≤7 days before the nearest deadline, it warns that after settlement it will be applied in full even to a shorter period (FR4.4, TIM-009/4).

### TIM-023 — Interest at a numerical limit

1. If the weekly interest of an envelope would exceed the balance limit of DAT-015, the interest of this envelope for this cycle is the largest amount that still fits (the headroom, possibly 0). The cycle completes normally; no cycle stays unfinished and no write is blocked.
2. The cycle breakdown row of that envelope records `capped = true` (TIM-024); the unpaid whole halers are discarded and not recomputed later, while `carryAfter` is still the sub-haler remainder of TIM-022 point 4. The summary banner mentions that the limit was reached; the parent may lower the rate at any time by the ordinary rate change.
3. The rule applies to the envelope that hits a limit only; other envelopes of the same cycle are settled normally. Positive interest is still a single `INTEREST` item per envelope and cycle.
4. This is the only place where an amount is limited without rejection, and it is visible in the breakdown; deposits, transfers, bonuses and corrections that would exceed a limit continue to be rejected in full (DAT-015).

### TIM-024 — Cycle breakdown and check of the interest calculation

1. A completed cycle stores `cycleId`, `scheduledFor`, `actualProcessedAtUtcMs` and an immutable breakdown `rows` of every envelope assessed for interest, including zero results; an empty breakdown means the cycle had no envelope to assess.
2. A row holds the child and envelope identifiers, `baseHalers` (the envelope balance before the cycle), the applied `rateUnits` and its source (`global` or `individual`; an individual 0 % stays distinguishable from inheritance), `interestHalers`, `capped` (TIM-023) and `carryAfter` (TIM-022 point 4). A comment or only a total over several envelopes is not sufficient.
3. A positive result has exactly one `INTEREST` item with the same cycle, child, envelope and amount; a zero result has none. The breakdown and the items must agree one to one.
4. A cycle is settled in the serialized write path before any later write (TIM-002), so the stored base is the balance at that point. Full domain validation (DAT-013 point 7) does not compare the base with a reconstructed balance; it verifies that `interestHalers` and `carryAfter` follow from the stored base, rate and the previous remainder of the same envelope (TIM-022 point 4), never from today's rate or inheritance source.
5. The breakdown, the items and the advance of the schedule are stored atomically with the completion of the cycle (TIM-017). A zero result needs no financial operation but its row is stored (the remainder must not be lost).
6. A mismatch rejects an import candidate or an export (DAT-013 point 7); it is never repaired automatically. A change of the calculation rules is a change of the export `formatVersion` (SPR-008).

### TIM-025 — Simulator contract, horizon and result states

1. Both simulator variants use a model of one envelope with a constant initial balance, an assumed weekly deposit and rate. Matching, other envelopes and future rule changes are not modeled. The result is an estimate based on the inputs, not a guarantee of permissibility of future operational operations.
2. Monetary inputs of the initial balance, weekly deposit and any target must be in the range 0 to `MAX_MONEY_HALERS` under DAT-015, the rate in the exact units of TIM-022. For the variant with a specified number of weeks, whole `N` from 0 to 5 200 inclusive is permitted. Invalid inputs shall be rejected before calculation shortcuts; they must not be silently clipped, rounded to another rate or replaced by a default value.
3. One simulation week has a fixed order: add the weekly deposit, verify the balance limit, calculate interest with the shared TIM-022 function, add it and verify the balance limit again. Interest and the sub-haler remainder are computed in each week by the TIM-022 function. Neither a one-off rounding of the result over multiple weeks nor any other mathematical approximation shall be used.
4. The estimate of time to target first, given valid inputs, verifies the initial balance. If it already covers the target, it returns achievement in 0 weeks. Otherwise achievement is assessed only after each complete valid weekly step, at most after 5 200 weeks. The result expresses the number of simulation weeks, not an exact calendar date or a proportionally shortened first period.
5. The target estimate distinguishes at least these mutually unambiguous results: achieved in a specific number of weeks; provably unattainable with these inputs; not achieved within the 5 200 week horizon; application numerical limit; invalid input. These meanings must not be encoded by an ambiguous sentinel maximum or a successful value 5 200 without information whether the target was actually achieved.
6. Proven unattainability occurs, for example, when the target is above the balance, the weekly deposit is 0 and the balance is 0 or the rate is 0. With unchanged inputs, the balance then cannot change. Conversely, mere non-achievement within 5 200 weeks does not entitle one to claim that the target will never be achieved.
7. If the target is achieved exactly after the 5 200th valid week, the result is achieved in 5 200 weeks. If it is not achieved even then and unattainability is not proven, a result of not achieved within the horizon is returned together with the valid balance after the last evaluated week, not a pretended achievement time.
8. The variant for the amount after a specified `N` weeks returns a successful amount only after all `N` valid weeks. `N = 0` returns the valid initial balance. Too large an `N` is an invalid input, not a request automatically shortened to 5 200. Zero growth itself is not an error of this variant; it may return the unchanged balance.
9. If the sum of the deposit or subsequent interest exceeds the balance limit, the result is a numerical limit with identification of the first invalid week and the available last valid balance after a whole week. An invalid step is not successful achievement of the target, even if its theoretical amount would exceed the target. Neither the SQLite `INTEGER` maximum, nor a product maximum, nor a partial step as a successful forecast is returned.
10. A zero target is, for the pure calculation function, an already achieved target in 0 weeks; this alone does not determine whether the UI allows creating an operational envelope with a zero target. Such envelope input rules will be unified in their domain block. All simulations are non-binding and must not write to the ledger, complete cycles or change the bank plan.
11. The original sample functions with floating-point numbers, silent clipping to the 5 200 horizon, a return sentinel, saturation to the SQLite `INTEGER` maximum, or an ambiguous `weeks` return are not the final contract. Upon unification of the documents, they shall be replaced by this contract, not retained as equivalent alternative rules.

### TIM-026 — Default schedule of a new bank

1. At the first setup of a new family bank, the application pre-fills the settlement day Sunday and local time 18:00 in the bank zone under TIM-001. The parent may choose another day or time before confirmation.
2. The pre-fill itself does not activate the calendar. Activation occurs only upon confirmation and saving of the first complete settlement setting under TIM-007. The first cycle is the nearest corresponding deadline strictly after this activation; the preset does not create entitlement for previous weeks.
3. The default schedule shall not be applied as a replacement for an already stored setting, when adding another child, or on import of an existing bank. Subsequent actual schedule changes are governed by TIM-009 and other plan rules.
4. The MVP UI does not introduce a narrower list of days, times or zones. The parent may choose any day from Monday to Sunday, any time `HH:mm` and any IANA zone `Area/Location`; no other offering restrictions are introduced. Validity of the choice is verified only under TIM-001 and TIM-005 to TIM-007. The same full choice applies to later changes under TIM-008 and TIM-009.

### Acceptance examples confirmed so far for time and interest accrual

- **Travel:** The bank was set up in the `Europe/Prague` zone with settlement on Sunday at 18:00. After changing the server (Pi) system zone to `America/New_York`, settlement remains on Sunday at 18:00 according to `Europe/Prague`, not according to the local time of the client device.
- **Transfer to another server:** The backup contains `bankZoneId = Europe/Prague`. After import to a server with system zone `Asia/Tokyo`, the bank zone does not change.
- **Seasonal time change:** At a normal transition between summer and winter time in the `Europe/Prague` zone, settlement set to 18:00 remains at 18:00 local bank time. It is not anchored to the same UTC offset throughout.
- **Deposit after a due deadline with a delayed server tick:** The envelope has 1 000 Kč and a weekly rate of 1 %. Settlement is due on Sunday at 18:00, the tick has not yet run. When a deposit of 500 Kč is entered at 18:02, interest of 10 Kč is first credited and then a deposit of 500 Kč. The resulting balance is 1 510 Kč, not 1 515 Kč. A later tick does not interest the same cycle again.
- **Rate change after a due deadline:** Before changing the global rate from 1 % to 2 %, all due cycles are first settled under the rate to date. The new rate does not affect already due or completed cycles.
- **Change exactly at the deadline:** If a cycle has a scheduled deadline of 18:00, a new change made at 18:00 follows only after processing of this due cycle.
- **Zero interest:** The envelope's interest after rounding comes to 0 halers. No `INTEREST` entry arises, but cycle completion is stored. Reopening the application or running the server tick does not interest the same cycle again.
- **Whole cycle with no financial entries:** All assessed envelopes have zero interest. The cycle is completed with no financial operation and without increasing `operationSequence`. The next cycle is nevertheless scheduled under the bank schedule, not according to the last non-zero interest.
- **Rejected deposit after settlement:** Before the deposit, the due cycle is successfully completed, but the deposit itself subsequently fails final validation or a new confirmation. The deposit is not posted; the already completed interest cycle remains preserved.
- **Clock set back:** After the Sunday cycle completed, the server clock is set back to Friday. No interest arises and nothing is reversed; deposits still work and a non-blocking banner mentions the clock. When the clock passes the completed Sunday instant, the next cycle is the following Sunday, not a repeat of the completed one.
- **Boundary after a schedule change:** The Sunday 25. 10. cycle is completed; the clock is corrected back to Friday and the parent changes the schedule to Saturday 18:00. Saturday 24. 10. is before the boundary, so the first new cycle is Saturday 31. 10.
- **Long downtime without confirmation:** The Pi was off for eight weeks. After start all eight cycles are settled in order, each with its own record, without asking the parent; one summary banner reports the total.
- **Multiple missed weeks:** At a rate of 1 % and an initial balance of 1 000 Kč with no further movements, three missed cycles are settled with interest of 10 Kč, 10,10 Kč and 10,20 Kč. The balance will be 1 030,30 Kč. Each cycle has its own scheduled deadline and completion record; its positive interest is a separate ledger entry, actually posted only upon settlement.
- **Nonexistent time at the spring change:** The bank zone is `Europe/Prague` and the schedule is Sunday 02:30. On the day clocks move from 02:00 to 03:00, the deadline of that cycle moves to 03:30. The cycle is processed exactly once; the following Sunday the deadline is again 02:30.
- **Double time at the autumn change:** At the repetition of Sunday time 02:30 in the `Europe/Prague` zone, the cycle is due at the first occurrence with offset UTC+02:00. The second 02:30 with offset UTC+01:00 does not establish a new cycle nor credit interest again. If the tick processes the cycle only at the second occurrence, it merely settles the same still-uncompleted cycle.
- **Short first period:** A new envelope is created on Sunday at 17:59 and receives a deposit of 1 000 Kč. At joint settlement at 18:00 and a rate of 1 % it gains full interest of 10 Kč. Seven days of envelope existence or proportional shortening of interest are not required.
- **First setup on the deadline day:** The bank is first set up on Sunday at 17:58 with a schedule of Sunday 18:00. The first cycle is that same day at 18:00; no cycles for previous weeks are created. Upon activation exactly at 18:00, the first deadline is only the following Sunday.
- **Creating an envelope exactly at the deadline:** With a schedule of Sunday 18:00, before creating a new envelope made at 18:00, the due cycle of the existing bank is first completed. The new envelope gains no interest from it and its first possible cycle is only the next future deadline.
- **Deliberate change of bank zone:** After verification, the parent changes the bank zone from `Europe/Prague` to another supported zone. Before the change, due cycles are completed under the original schedule; completed cycles retain the original zone, offset, deadline and interest entries. Merely changing the server (Pi) system zone would not make this bank zone change.
- **Immediate day change:** After completed Sunday settlement, on Monday the parent changes the schedule from Sunday 18:00 to Wednesday 18:00. The next settlement takes place this Wednesday at the full rate, even though only three days have elapsed since the last deadline. The original future Sunday no longer establishes a separate cycle.
- **New today's deadline has already elapsed:** If the corresponding today's deadline of the new schedule has already elapsed at the moment of the change or is just due, it shall not be used as an additional new cycle. The nearest strictly future deadline is selected and the parent sees it before confirmation.
- **Stale tick run after a change:** After a successful change from Sunday to Wednesday, a tick started before the change for Sunday is still finishing. It shall not post interest merely because of its original deadline; before writing, it re-verifies the current valid plan and completed cycles.
- **Saving an unchanged schedule:** Repeatedly saving the same day, time and zone itself does not create a new cycle nor change its identity. Any still due cycles are nevertheless processed under the normal rules.
- **Same identity under concurrency:** The nearest cycle has `scheduledFor = T`. UI and tick use the same `cycleId = T` for it and any `operationId = interest:T`. The common writing path completes it exactly once and atomically stores the next cycle.
- **Crash during plan advancement:** During completion of cycle T, an interruption occurs. After recovery, either completed cycle T, all its financial impacts and the advanced next cycle are stored, or unfinished cycle T remains without these impacts. A state must not arise that, due to separate plan advancement, skips an unposted cycle.
- **Zero cycle advances the plan without an operation:** Cycle T comes out zero everywhere. Its completion and the advanced next cycle are stored atomically, but no `interest:T` operation nor new `operationSequence` arises.
- **A real change recomputes the next cycle:** After settlement, the parent changes the settlement day. The `next_cycle` is recomputed from the new setting atomically with saving it, and the old future instant ceases to apply. A delayed tick run for the old instant must not complete it; it reloads the current state.
- **Reused token:** The token of a successful schedule change is submitted again with a rate-change form, or again with a different target day. The first fails verification (another form kind) and is rejected; the second returns the original result. Neither changes schedule, rates or ledger.
- **Binding deadline after a zone rules change:** In a hypothetical rules change, for a schedule of 18:00 a deadline of 16:00 UTC with original offset UTC+02:00 is already stored. The new rules use UTC+01:00 at the same deadline. The stored cycle remains at 16:00 UTC, i.e. newly at 17:00 local time; the application shall explain the difference. The next still non-binding week is scheduled again at the set 18:00 under the new rules, i.e. at 17:00 UTC.
- **Tick resumes missing processing:** One tick run fails after successful completion of a cycle. The next tick, approximately a minute later, loads the current persistent plan and processes already due cycles after all checks. It does not repeat the previous completed cycle.
- **Stopping a container is not a promise of background running:** The operator stops the container and during this time the server runs no tasks. The specification does not promise crediting or a banner during this time. After startup, the valid plan is evaluated and settlement under normal checks.
- **Exact rate:** A rate of 1.25 % is stored as 125 units and at a base of 1 000 Kč gives interest of 12,50 Kč. History and simulator may display the same rate without conversion via a binary floating-point number.
- **Monthly and yearly quoted rates:** `ratePeriod = year`, rate 5.20 % (520 units), base 1 000 Kč (100 000 halers): `100 000 × 520 / 520 000` = 100 halers, i.e. 1 Kč per weekly cycle (0.1 % per week), remainder 0. `ratePeriod = month`, rate 4.00 % (400 units), same base: `100 000 × 400 × 3 = 120 000 000`, divided by 130 000 gives 923 halers and `carryAfter = 10 000`.
- **A remainder is carried, not lost:** At a base of 40 000 halers and a rate of 1 % per year (100 units) the product is 4 000 000; with D = 520 000 the first cycle pays 7 halers with `carryAfter = 360 000`. The base is now 40 007 halers, so the next cycle has total 40 007 × 100 + 360 000 = 4 360 700 and pays 8 halers with `carryAfter = 200 700`. Settlement and simulator return identical results.
- **Unsupported precision and range:** Neither a rate of 1.234 % nor 100.01 % can be stored; they must not be changed to 1.23 % or 100 %. Rates of 0 %, 0.01 % and 100 % are within the permitted range.
- **Zero individual rate:** The global rate is 1 % and the envelope has an explicitly set individual rate of 0 %. 0 % is applied; no substitution by the global rate is performed merely because the individual numeric value is zero.
- **Interest at the maximum:** The envelope has 99 999 999,00 Kč and the weekly interest would be 5,00 Kč. The cycle credits 0,99 Kč, records `capped = true` and completes; the next cycle credits 0.
- **Other envelopes unaffected:** A capped envelope does not stop the interest of the child's other envelopes in the same cycle.
- **Period check is not today's interest accrual:** A cycle has a base of 1 000 Kč, a stored rate of 1 % and interest of 10 Kč. Today's rate is 2 %. Full validation verifies 10 Kč under the stored 1 %; reconstruction adds the stored 10 Kč and does not create another 10 or 20 Kč.
- **Zero result has explanation and order:** A cycle after a financial operation with `operationSequence = 38` assesses an envelope with a base of 49 halers and a rate of 1 % per week (D = 10 000). The product 4 900 is below D, so the breakdown stores interest 0, `carryAfter = 4900`. No `INTEREST` entry nor new sequence number arises merely for this cycle; full validation nevertheless verifies the remainder. After the next cycle the remainder 9 800 is still below D; after the third, 14 700 pays 1 halér and carries 4 700.
- **Mismatch of period result is not repaired by recalculation:** The breakdown and ledger of an import candidate contain interest of 20 Kč at a stored base of 1 000 Kč, a rate of 1 % and the stored carry. Full validation (DAT-013 point 7) detects the mismatch and rejects the candidate. It does not reduce the amount to 10 Kč, does not create a correction and does not consider agreement of sums alone sufficient.
- **Unattainable target:** The initial balance is 0, the weekly deposit is 0, the rate is 1 % and the target is 1 Kč. The balance can never change, so the estimate returns proven unattainability with these inputs, not 5 200 weeks.
- **Simulation horizon boundary:** Balance 0, weekly deposit 1 haler and rate 0 %. A target of 52 Kč is achieved in exactly 5 200 weeks. A target of 52,01 Kč with the same inputs leads to a result of not achieved within the horizon, with a balance of 52 Kč; it is not labeled as never attainable.
- **Numerical limit is not a successfully achieved target:** The balance is 60 000 000 Kč, deposit 0, rate 100 % and target 90 000 000 Kč. The first week would create 120 000 000 Kč, which exceeds the limit. The result is a numerical limit in the first week, not achieved in one week or a successful amount clipped to the maximum.
- **No silent clipping of the number of weeks:** A request for the amount after 6 000 weeks is invalid and must not return the amount after 5 200 weeks. A request for 0 weeks with other valid inputs returns the initial balance.
- **Validation before shortcut:** The initial balance already exceeds the target, but the rate is 101 %. The function returns invalid input, not successful achievement in 0 weeks, which would hide the invalid rate.
- **Preset is not activation:** At first setup, Sunday 18:00 is offered in the adopted bank zone. Until the parent saves the complete setting, no settlement calendar nor interest for time spent in the wizard arises. After confirmation, the first deadline is determined under TIM-007.
- **Full schedule choice:** At first setup, the parent changes the preset to Tuesday 07:05 in the `America/New_York` zone. The choice passes if it satisfies TIM-001 and TIM-005 to TIM-007; the UI must not reject it merely because it is not in a narrower list. The same full choice applies to a later change under TIM-009.
- **Import does not restore default Sunday:** An imported bank has settlement on Wednesday at 17:30. The preset for a new bank does not switch it to Sunday 18:00 nor rewrite its schedule and next cycle.
- **Warning outside 0.1–5 % does not block:** The parent stores a rate of 10 %. The summary warns "Attention: 10 % per week ≈ 14 000 % per year. Banks offer ~2 % per year." (cs: "Pozor: 10 % týdně ≈ 14 000 % ročně. Banky dávají ~2 % ročně.") and requires new confirmation; after confirmation, 10 % is stored. The range nor cooldown is thereby changed.
- **Gaming by increasing before the deadline:** On Friday the parent increases the rate 1 % → 5 % with a deadline of Sun 18:00. The summary adds "The increase will, after settlement, be applied in full even to a shorter period." (cs: "Zvýšení se po doúčtování použije v plné výši i na kratší období.") and shows the first deadline Sun 18:00. Due cycles are settled before the change under TIM-002.

## 3. Operations and state transitions

Normative are OPR-001 to OPR-029 below; workflow and open points are governed by `revision-status.md` (guardrail and handover in §7).

### OPR-001 — Remainder of a partially allocated deposit

1. If, on depositing a child's money, the parent manually allocates less than the total deposit amount into envelopes, the application automatically allocates the entire unallocated remainder into the same child's default envelope "Savings". The remainder is the difference between the total deposit amount and the sum of manually allocated amounts.
2. If the parent does not allocate the deposit at all, the entire deposit amount is allocated into the default "Savings" in accordance with the original FR2.7.
3. The automatically allocated remainder is part of the same child's own deposit, not a new deposit, parent bonus or internal transfer. The total amount of own deposit is thereby not increased.
4. The confirmation summary before saving shall show the total deposit amount, final allocation to individual envelopes and shall explicitly designate the amount of the automatically allocated remainder into "Savings". Automatic allocation must not be hidden from the parent.
5. The whole deposit allocated in this way is made as one atomic operation under DAT-010 and is subject to check of confirmed impacts under DAT-011. Allocation validation is supplemented by OPR-002 to OPR-005; specific matching conditions are addressed separately.
6. Instead of typing the amounts, the parent may select one envelope for the whole deposit or an even split among all active envelopes of the child including the default one. Both only fill in the manual allocations; all other rules apply to them unchanged. In an even split each envelope gets the same amount in whole crowns, or in whole halers if there is less than 1 Kč for each, and the rest is the remainder under point 1. If a change of the envelopes before the confirmation would change the amounts of an even split, a new summary is required (DAT-011).

### OPR-002 — Rejection of excessive deposit allocation

1. The sum of manual allocations into envelopes must not exceed the total specified amount of the child's own deposit. Upon exceedance, the application shall not permit confirmation and shall show by how much the sum of allocations exceeds the total amount.
2. The parent must correct the input. The application itself does not reduce allocations, does not reallocate them, nor increase the total deposit amount to their sum.
3. The domain path on execution also verifies the rule. An invalid allocation is rejected in whole without financial entries, changes to balances or metrics and without drawing on the matching budget under DAT-010.

### OPR-003 — Zero parts of an allocated deposit

1. A manual allocation of 0 Kč is understood as no allocation into the given envelope. By itself it is not an allocation error and no ledger entry or metric change arises for its zero amount.
2. The deposit remainder is allocated under OPR-001. If all manual allocations are zero, from the allocation perspective this is an unallocated deposit and its entire amount goes into the default "Savings".
3. A zero part must be distinguished from a zero total deposit amount. A zero total deposit is not permitted by this rule; its positivity is set by OPR-005.

### OPR-004 — Unification of allocations into the same envelope

1. If the input of one child's own deposit contains multiple manual allocations into the same envelope, the application shall sum them before creating the confirmation summary into a single resulting amount for this envelope. Envelope matching is determined by stable identifier under DAT-004, not by name.
2. The automatic remainder under OPR-001 is added to any manual allocation into the default "Savings". The summary shall show the resulting total amount into "Savings" and the amount of the automatically allocated remainder, so that both pieces of information are distinguishable.
3. For each envelope with a positive resulting allocation, exactly one `CHILD_DEPOSIT` entry for this resulting amount arises in this operation. Zero allocations do not create an entry under OPR-003. Any `MATCHING` entry remains separate under DAT-010.
4. The sum of resulting allocations equals the total amount of the child's own deposit. Summation and monetary checks are subject to DAT-015, without overflow or clipping of amounts. Invalid inputs must not be hidden by merging; positivity is set by OPR-005.
5. Matching is assessed over the final allocation into the envelope under OPR-010, not separately over individual input rows.

### OPR-005 — Positive own deposit and non-negative allocations

1. The total amount of the child's own deposit must be positive: at least 1 haler, i.e. 0,01 Kč, and at most `MAX_MONEY_HALERS` under DAT-015. A zero or negative total deposit cannot be confirmed or posted.
2. Each manual allocation must be non-negative and within the monetary range of DAT-015. Zero parts are ignored under OPR-003; a negative part is always invalid.
3. Validity of individual amounts is verified before summing repeated allocations, calculating the remainder and further normalization. A negative part cannot be used to reduce the sum of allocations or to compensate another part.
4. An invalid input is rejected without writing any part of the deposit operation under DAT-010. A negative deposit is not a substitute for a withdrawal nor a financial correction.

### OPR-006 — One-off parent bonus into one envelope

1. One manual operation of a one-off parent bonus goes into exactly one chosen child envelope. It creates one `PARENT_BONUS` entry, which increases the balance and bonus metric of this envelope by the specified amount; own deposits do not change.
2. The MVP does not provide splitting one parent bonus into multiple envelopes. If the parent wants to add bonuses to multiple envelopes, they shall be entered as separate bonus operations with separate identifiers and confirmations under DAT-010.
3. A parent bonus never triggers matching and does not draw on its budget, even if the target envelope has active matching. The allocation rules in OPR-001 to OPR-005 do not apply to this bonus.
4. The bonus amount is subject to OPR-007 and the monetary limits of DAT-015. Parent verification under FR1.3, the optional note under FR3.5 and validation of admissibility of working with the target envelope continue to apply.

### OPR-007 — Amounts of other manual financial operations

1. The specified amount of a parent bonus, withdrawal and transfer must be positive, from 1 haler to `MAX_MONEY_HALERS` inclusive. The sign of the respective balance changes is determined by the operation type, not by the parent entering a negative amount.
2. A normal financial correction under DAT-003 has a signed non-zero balance change `d`, whose absolute value is from 1 haler to `MAX_MONEY_HALERS` inclusive. A positive correction increases the balance and a negative one reduces it; admissibility is further limited by the current balance and the monetary limits (DAT-006, DAT-015).
3. Neither a zero parent bonus, zero withdrawal, zero transfer, nor a normal correction with `d = 0` can be confirmed or posted. The application shall mark them as invalid input and shall not create zero entries nor an empty financial operation.
5. Amount validation does not substitute other operation conditions. Withdrawal and transfer must not exceed the source envelope balance, a transfer has two different envelopes of the same child under DAT-010 and DAT-013, and all impacts must pass DAT-015 limits. An inadmissible operation is rejected in whole, without automatic shortening under DAT-011.
6. A withdrawal under the original FR5.1 is from exactly one chosen envelope. Its `WITHDRAWAL` entry reduces the balance by the specified amount and by the same amount increases the withdrawal metric. A withdrawal does not add an automatic penalty under FR5.2 and is not a substitute for a transfer between envelopes.

### OPR-008 — Explanatory meaning of a correction reference

1. An optional reference under DAT-007 merely explains the connection of a correction with a specific earlier entry of the same envelope. It is not an instruction to reverse the original entry nor the whole original operation.
2. A reference does not require agreement of the selected category with the type of the original entry, an opposite sign, or limiting the amount to the original entry or its still-uncorrected remainder. Admissibility of each correction is determined by its own specified impacts and the current balance under DAT-003, DAT-006 and DAT-015.
3. Multiple corrections may refer to the same original entry. A correction may also refer to an earlier correction entry of the same envelope. A reference must not point to itself or to a not-yet-posted entry and must satisfy the structural checks in DAT-013.
4. The original entry, its type, amount, note and other metadata remain unchanged under DAT-002. A reference does not replace the amount and category entered by the parent and does not introduce financial automation; OPR-009 excludes that.

### OPR-009 — Normal correction without follow-up financial automation

1. A normal financial correction performs only the balance change entered by the parent and the corresponding metric changes under DAT-003. The rule applies with a reference to the original entry and also without one.
2. No normal correction creates new matching, even if it is positive and classified into own deposits. It also does not automatically return or recalculate related previously credited matching, other bonuses or already posted interest.
3. A normal correction does not change the exhausted or remaining amount of the matching budget. This also applies to a correction of an own deposit or a correction with the bonuses category referring directly to a `MATCHING` entry; reducing the bonus metric is not a return of budget drawdown.
4. If the parent wants to correct also related bonus or interest money, they shall enter another separate correction under the same rules. The application shall not itself calculate or post these additional impacts and does not change original financial entries.

### OPR-010 — Minimum deposit for matching by allocation into an envelope

1. Matching is evaluated separately for each envelope with a positive final own allocation in the current deposit operation. The minimum deposit is compared with this allocation, not with the total amount of the child's deposit into all envelopes.
2. The resulting amount after merging allocations under OPR-004 is used. For the default "Savings" it includes any manual allocation and the automatic remainder under OPR-001.
3. An allocation exactly equal to the set minimum satisfies the condition. If the allocation is lower, matching for this envelope does not arise from this operation. Upon satisfying the minimum, any bonus is calculated from this entire own allocation, not only from the part above the minimum; other matching conditions must continue to be satisfied.
4. Earlier separate deposits are not summed into the minimum. Two separately confirmed deposits remain two operations under DAT-010, even if they go into the same envelope shortly after each other.
5. This rule does not change the exclusion of parent bonuses, transfers and corrections from new matching. Matching created from an allocated own deposit remains part of the same atomic operation under DAT-010.

### OPR-011 — Matching coefficient expresses the parent contribution

1. The entered matching coefficient `X` expresses the amount of parent bonus attributable to one crown of the child's own deposit. It does not express the total multiple including the own deposit.
2. Before rounding and any budget limiting, the parent bonus equals the own allocation into the envelope multiplied by `X`. A coefficient of 1 means the same amount from the parent as from the child; a coefficient of 2 means twice the parent amount, so the total increase before limiting is three times the own allocation.
3. The parent interface, confirmation summary and information about the rule always explain the ratio as "Parent adds X Kč for every 1 Kč of the child" (cs: "Rodič přidá X Kč za každou 1 Kč dítěte") or an equivalently unambiguous statement with the sides identified. A bare unlabeled "2×" alone must not be the only information about the meaning of the rule.
4. Upon final unification, the original US1.7 and related labeling shall be unified with this meaning. Existing matching examples 1:1 remain a contribution of 1 Kč from the parent for 1 Kč from the child. OPR-012 sets the exact representation and range of the coefficient.

### OPR-012 — Exact matching coefficient and bonus calculation

1. The coefficient is stored as integer `coefficientHundredths` in hundredths of the parent contribution per unit of the child's own deposit. Coefficient 0.50 is 50 units, 1.00 is 100 units and 1.25 is 125 units. OPR-011 determines the meaning of the contribution.
2. The permitted range is 1 to 1 000 units inclusive, i.e. coefficient 0.01 to 10.00 with a step of 0.01. A zero or negative coefficient is not a valid matching setting. Stopping bonuses is done by a separate action to turn off matching, not by storing a zero coefficient.
3. Unsupported precision or a value outside the range shall be rejected on entry and import alike. The coefficient must not be silently rounded or clipped to a supported value.
4. For a positive final own allocation `A` in halers and a valid coefficient `U`, the theoretical bonus is calculated exactly as `HALF_UP(A * U / 100)` to whole halers, equivalently `floor((A * U + 50) / 100)`. No floating-point number shall be used and the intermediate calculation must not overflow.
5. Calculation and rounding are performed once for the final allocation into the given envelope after normalization under OPR-004, not separately for the original input rows. The minimum allocation under OPR-010 and other matching conditions continue to apply.
6. Any limiting of the actual bonus by the remaining budget follows the calculation of the theoretical bonus under the original V3.6. The theoretical bonus is an intermediate calculation, not itself a stored financial entry. Stored impacts of the whole operation must pass DAT-015; budget limiting cannot be confused with silent clipping of a monetary limit.

### OPR-013 — Expiry of matching at the end of the day and a fixed end instant

1. If the parent sets an end date for matching, the rule is valid from a time perspective for the entire selected local calendar day in the bank zone valid when this setting was stored. In the MVP the parent does not enter a separate end time.
2. Upon saving, the application determines a specific instant `expiresAt`, corresponding to the beginning of the following local calendar day in this zone. "Beginning" means the first valid instant of that day under the available zone rules; if this entire local day is skipped, the beginning of the nearest following existing day shall be used. At a repeated midnight, the earlier occurrence shall be used. Any shift of a nonexistent beginning of day must be explainable from the stored time context.
3. The time condition for matching is satisfied only before `expiresAt`. Exactly at this instant and later, matching no longer applies. Admissibility is verified according to the server time (TIM-010) at final execution of the operation, not according to the time the form was opened.
4. The entered date and the specific `expiresAtUtcMs` are stored on the rule; the stored instant is authoritative. A later change of the bank zone, of the server system zone or an update of zone rules does not shift this already determined end. The application explains any other local equivalent in an understandable way.
5. If matching expires between the confirmation summary and final execution and financial impacts thereby change, DAT-011 applies: the entire deposit operation is not performed and an updated summary and new confirmation are required.
6. Editing an active rule is governed by OPR-018, finality of termination by OPR-019 and validation of the entered date upon creation or editing by OPR-020.

### OPR-014 — Optional matching restrictions and their zero values

1. End date, finite budget and minimum deposit are independently optional restrictions. The parent may set any combination or none of them. Each matching must have a valid coefficient under OPR-012 and satisfy lifecycle rules.
2. An unset end date means no time end; no substitute maximum date is created. If a date is set, OPR-013 determines the time boundary.
3. An unset minimum is semantically normalized to 0 Kč, i.e. with no minimum boundary. An explicitly entered minimum may be from 0 to `MAX_MONEY_HALERS` inclusive. Validity of the minimum does not establish entitlement to matching without a positive own allocation under OPR-010.
4. An unset budget means no budget ceiling. This state must be distinguishable from a finite budget and must not be replaced by zero, a product maximum or another numeric sentinel.
5. An explicitly entered finite budget must be positive, from 1 haler to `MAX_MONEY_HALERS` inclusive. A zero or negative budget and a negative minimum are invalid; the application must not silently interpret them as an unset restriction.
6. The budget relates to the respective specific matching, not jointly to all envelopes or the family, in accordance with the original FR6.2. An unlimited budget does not cancel the monetary limits of the whole operation under DAT-015.

### OPR-015 — Zero matching without a financial entry

1. A `MATCHING` entry arises only for a positive actually credited bonus amount. A zero result, including a theoretical bonus rounded to 0 halers, does not create a zero financial entry.
2. The own deposit itself is normally posted under DAT-010 if other conditions are satisfied. Absence of a matching entry does not make it a failed or empty financial act.
3. A zero bonus does not draw on the budget. Rounding to zero alone neither ends nor turns off matching, as long as other conditions of its validity persist. Exhaustion of an actual finite budget is a different state under OPR-016.

### OPR-016 — Drawing down a matching budget based on history

1. Each specific matching has a stable unique `matchingId` of type UUID. Each of its `MATCHING` items stores this link. Different matchings have different identities, even if they have the same envelope and parameters.
2. The authoritative amount drawn down for a specific matching is the sum of all its actually credited positive `MATCHING` items. Reconstruction sums the stored amounts; it does not recalculate old bonuses according to today's rules. Parent bonuses and corrections do not enter this sum; the current envelope bonus metric does not replace it.
3. For a finite total budget `B`, the remaining amount is `B - amount drawn down`. An unlimited budget has no numeric remaining amount nor a fictitious product cap under OPR-014. Any sum of historically paid-out bonuses of an unlimited matching is not one of the envelope's four main metrics and does not itself introduce a budget cap; however, all stored financial impacts remain subject to DAT-015.
4. If the matching conditions are met and a positive finite budget remains, the actual bonus is the minimum of the theoretical bonus and the remaining budget according to the original V3.6. For an unlimited budget, the whole theoretical bonus is used. Only the actually credited amount is drawn down.
5. If the actual bonus consumes the whole remaining finite budget, the matching is marked as exhausted and further deposits no longer receive a bonus from this exhausted rule. This applies even when the budget is exactly exhausted without reducing the bonus. Any reduction due to the budget and its exhaustion must be recognisable in the summary and history in accordance with the original V3.6.
6. The financial items of the deposit and matching and the exhausted marking are atomic under DAT-010. A rejected operation draws down no budget and must not mark the rule as exhausted. Repeating a successful request does not repeat the drawdown.
7. The drawdown of a finite budget is the `SUM` of the `MATCHING` items of the rule (DAT-001 point 4); the remainder is the budget minus that sum. A negative remainder must not be clipped to zero; it is a ledger inconsistency under DAT-014.
8. (Removed: there is no budget projection to reconstruct. The number is not reused.)
9. Sums and intermediate calculations must be precise and without overflow. Budget limitation of the actual bonus is not permission to reduce the bonus according to balance headroom. If the resulting whole operation exceeds the respective limit DAT-015, the whole is rejected without a deposit, bonus and drawdown.

### OPR-017 — Matching outcome stored on the deposit item

1. When a positive own allocation goes to an envelope that has or had a matching rule, its `CHILD_DEPOSIT` item stores `matchingId` and `matchingReason`. For an envelope that never had a rule neither is stored. No separate evaluation record exists.
2. `matchingReason` is one of `inactive` (rule already terminated), `expired` (the instant of the deposit is at or after the rule's `expiresAtUtcMs`, OPR-013), `belowMinimum`, `exhausted` (finite budget already used), `zeroNoItem` (theoretical bonus rounds to zero), `capped` (bonus reduced to the remaining budget) or `applied` (bonus credited in full). When several apply, the first in the listed order is used. If the deposit is the first action to recognize the rule's expiry (OPR-019 point 4), the rule is terminated with reason `expired` in the same transaction and the deposit's reason is `expired`, not `inactive`.
3. A positive actual bonus has exactly one `MATCHING` item of the same operation and envelope with the same `matchingId` and `sourceDepositItemId` pointing to the deposit item; it exists exactly for the reasons `capped` and `applied`. A bonus never exists without its source deposit.
4. The remaining finite budget is the budget of the rule minus the `SUM` of its `MATCHING` items (OPR-016 point 7); full domain validation (DAT-013 point 7) verifies it in the order of `operationSequence`, never by the clock.
5. The outcome is determined from the rule as it is at final execution (DAT-010 point 6) and stored atomically with the deposit and bonus. Later edits of the rule (OPR-018) do not change it retroactively and the check never re-evaluates old deposits by today's coefficient, minimum or budget.
6. A mismatch between the reason, the items and the amounts rejects an import candidate or an export (DAT-013 point 7) and is never fixed by rewriting history.

### OPR-018 — Editing an active matching while preserving drawdown

1. A parent may edit the coefficient, minimum, end date and budget cap of an existing active matching. The same `matchingId` and the whole drawdown so far under OPR-016 are preserved. A parameter change does not establish a new matching nor zero out the drawdown.
2. New parameters apply only to new deposit operations after successful saving. Earlier bonuses and financial items are not recalculated nor changed. Changes respect common write coordination, the readiness of data and time and the priority of due cycles under DAT-010 and TIM-002.
3. A new finite total budget must be within the OPR-014 range and must not be lower than the drawdown so far. An exactly equal budget when drawdown is already positive is admissible and the rule immediately transitions to the exhausted state. A budget below the drawdown is rejected, without a change to parameters or history.
4. For a still active rule, the budget cap can also be removed or added. When adding a finite cap, the whole earlier drawdown from the cap-less period is also counted. If within the permitted range it is not possible to enter a budget at least equal to the drawdown, such a limitation cannot be saved.
5. On an actual change of the end date, the new end is determined under OPR-013 in the current banking zone; the date can also be removed. An unchanged date preserves the original specific end and its time context, even with a simultaneous edit of another parameter or an earlier change of the banking zone. Saving the form itself does not recalculate the end.
6. Admissibility of the edit is verified at final execution. A rule that has already expired, was exhausted or was manually terminated cannot be restored or changed by this form under OPR-019. An edit preview does not reserve its validity.
7. The confirmation summary will show the original and new parameters, the drawdown so far and the new remaining budget or cap-less state. It will explicitly warn of possible immediate exhaustion when reducing the budget to the already paid-out amount. Parameters and any transition to the exhausted state are saved atomically, without a financial item or a new ledger sequence number.

### OPR-019 — Final states of a matching without restoration and pause

1. A matching is active, or finally terminated due to separate manual disabling (`disabledByParent`), archiving of the envelope (`disabledArchivedEnvelope`) under OPR-025 or archiving of the profile (`disabledArchivedProfile`) under OPR-027, expiry or budget exhaustion. The MVP provides no separate pause and restoration of the same rule. In one envelope there may be at most one active matching under the original FR6.2.
2. Manual disabling means final termination. Expiry occurs under the OPR-013 boundary and exhaustion under OPR-016. An already terminated rule cannot be edited, reactivated or transferred to another state merely because another termination condition subsequently occurred.
3. The final state is preserved permanently together with the reason and the actual moment of its recording. For expiry, the original specific validity end remains separately preserved; the moment of later recognition must not give the impression of extended validity.
4. Expiry is assessed by the server time (TIM-010), at the latest before a domain action that would use or edit the rule. No separate exact waking at the moment of the end is necessary; delayed recognition nevertheless does not allow a bonus for a deposit after the stored boundary.
5. A recorded termination does not disappear on restart, a clock set back, a zone change, a correction or a metric change. The clock returning before `expiresAt` will not revive an already terminated rule.
6. If a parent wants to offer another matching, the parent explicitly establishes a new rule with a new `matchingId`, its own parameters and initial drawdown zero. The history, original drawdown and unused budget of the old rule remain distinguishable; they are not automatically transferred to the new rule.
7. Termination itself nor establishment of a new rule creates no financial movement, bonus, correction or return of drawdown. Preserving the old rule and its links to the ledger is mandatory; this is not deletion of history.

### OPR-020 — Future end when setting a matching

1. If an end is set at establishment or edit of a matching, its specific `expiresAt` must at final saving be strictly later than the current server time. An already elapsed end and an end exactly at the moment of saving are rejected, not saved as an immediately expired new setting.
2. Today's date in the respective banking zone is admissible if its end under OPR-013 has not yet occurred. An unset date means the absence of a time limitation under OPR-014; a future end is not required for a rule without this limitation.
3. The condition is verified again at execution, even if the form or preview was originally valid. An invalid new setting is not saved and the application explains the necessity to update the entry. Existing successful operations and period metadata are not changed thereby.

### OPR-021 — Establishing a new matching only after terminating the active one

1. A new matching becomes active after successful establishment with a new `matchingId` and zero drawdown. In the same envelope no other active rule must remain at that time.
2. If a still valid active rule exists in the envelope, establishment of another is rejected. A parent may edit the active rule under OPR-018, or terminate it by a separate explicit action and only then establish a new one.
3. The MVP provides no common action for atomic replacement of an active rule by a new one. Establishment must not silently terminate the previous rule, overwrite it or reset its drawdown. A separately confirmed termination remains valid even if the parent subsequently cancels or fails the establishment of the new rule.
4. At final execution, the current state, time validity and uniqueness of the active rule are verified again via the common serialized path under DAT-010. A rule whose expiry has already occurred is assessed under OPR-019; delayed recording of expiry must not force another manual termination or allow two active matchings.
5. The new rule, its initial budget state and assignment to the envelope are saved atomically, without a financial movement or a new ledger sequence number. The history of earlier rules remains preserved.

### OPR-022 — Protected and renamable default envelope

1. On establishment of a child, exactly one default envelope with its own stable ID, initial name "Savings" (cs: "Spoření") and zero balance and metrics arises atomically with its profile. Establishment itself creates no financial item under DAT-001. The initial name is stored in the language of the UI at that moment; from then on it is ordinary data that a parent can change (LOC-008).
2. The link of a child to this default envelope is stored by stable identity, not derived from the name. The default role cannot be moved to another envelope in the MVP. The default envelope cannot be archived or deleted separately, even at a zero balance.
3. A parent may rename the default envelope provided the general name rules are met. ID, default role, balance, metrics, settings and financial history do not change upon renaming. History preserves historical names under DAT-004.
4. The term "Savings" in the distribution rules denotes this default envelope with the original name, not a search for an envelope by text. Even after renaming, an undistributed deposit and the automatic remainder are directed into it under OPR-001. The summary uses the current name and clearly marks the default role and the automatic remainder.
5. Import of an existing profile does not establish a second default envelope nor restore its original name. It preserves its identity, role and stored data; complete backup validation must verify exactly one valid default envelope of each profile within the data management rules.
6. The whole profile can be reversibly archived upon meeting OPR-026. The prohibition of separate archiving of the default envelope does not prevent this parent action over the whole profile; the states of envelopes upon archiving a profile are set by OPR-027.

### OPR-023 — Optional positive goal without financial restrictions on reaching it

1. The target amount is optional for all envelopes, including the default. If it is set, it must be from 1 haler to `MAX_MONEY_HALERS` inclusive. A zero or negative stored target amount is invalid; the absence of a goal is a separate state, not a numeric zero.
2. Upon reaching or exceeding the goal, only information about its fulfillment changes. The target amount is not an upper balance limit, creates no financial movement and does not automatically restrict deposits, withdrawals, bonuses, transfers or interest accrual. The envelope is not archived and a matching does not terminate itself due to reaching the goal.
3. The balance may exceed the goal even by interest, a matching or another otherwise admissible movement. Independent money limits DAT-015 and other operation rules continue to apply.
4. A parent may later set, change or remove a goal upon meeting the envelope lifecycle rules. A change of goal does not change the balance, metrics, history nor the conditions of already posted movements. A new goal lower than the current balance is already fulfillled, not a reason for automatic withdrawal of the excess.
5. This restriction on operational target amounts does not change the clean simulation contract TIM-025, which also supports a zero hypothetical goal. The goal remains informational.

### OPR-024 — Reversible archiving of envelopes and read-only mode

1. Cancellation of an ordinary non-default envelope in the MVP takes place exclusively by archiving. Physical deletion of an individual envelope is not available even for an envelope not yet used; the only deletion path is deletion of the whole bank under SPR-032 (approved substantive change). The default envelope cannot be archived or deleted separately under OPR-022.
2. Archiving requires a zero current balance under FR2.9 and DAT-005. Before the change, due cycles are processed under TIM-002 and at final execution the current state is verified again. A non-zero balance is not automatically withdrawn nor transferred; the application explains the necessity to perform the respective financial operation first.
3. Archiving preserves the ID, belonging to the child, the whole history, financial metrics, name, caption, goal and inherited or individual rate setting. Metrics continue to be included in the child's lifetime totals under DAT-005. Archiving itself creates no financial movement.
4. While an envelope is archived, it is available only for reading. It is not possible to deposit into it, withdraw from it, transfer money through it, perform ordinary corrections. Its name, caption, goal and rate cannot be changed, nor can a matching be set. For ordinary changes the parent must first restore it.
5. An archived envelope is not included among envelopes assessed in new interest cycles nor among offers of financial operations. It remains available in the archive for displaying history and metrics under the original FR2.9. Archiving does not remove earlier cycle schedules or matching outcomes.
6. A parent may explicitly restore an envelope. The same identity, history, metrics and ordinary stored setting are restored; the balance remains zero. For an inherited rate, after restoration the then-current global rate is used, not automatically a stored historical substitute for the archive period.
8. Archiving and restoration use common write coordination and atomically change the respective non-financial state. The exception from read-only mode is the verified parent restoration itself; it does not mean permission for a financial correction before restoration.
9. The impact of archiving and restoration on a previously active matching is set by OPR-025. The availability of envelope actions inside an archived profile is set by OPR-027; first it is necessary to restore the profile itself.

### OPR-025 — Archiving an envelope finally terminates the active matching

1. Archiving an ordinary envelope simultaneously finally terminates its still-active matching, if such a rule exists. The termination reason is `disabledArchivedEnvelope` and captures the connection with envelope archiving; it is not a pause under OPR-019 nor a separate `disabledByParent`.
2. Before confirming archiving, the application explicitly warns the parent about termination of the affected active rule and that restoring the envelope will not restore the matching. Archiving the envelope and terminating its active matching are saved in a single database transaction. An archived envelope with a retained active matching must not arise.
3. A rule that has already been terminated for another reason is not rewritten to a new termination reason. At final execution, the current state and any actually occurred expiry under OPR-019 are verified.
4. Archiving does not change the exhausted nor remaining amount of the old budget and creates no financial item, correction or return of a bonus. Historical drawdown and links to the ledger remain preserved.
5. After restoring the envelope, the old matching remains terminated. If a parent wants to provide bonuses again, the parent establishes a new rule under OPR-021 with a new ID and separate initial drawdown zero. The unused remainder of the old budget is not automatically transferred.

### OPR-026 — Reversible archiving of a profile at a zero balance

1. A parent may terminate ordinary use of a child profile by reversible archiving. Physical deletion of an individual profile is not available in the MVP, even if the profile has no financial history yet; the only deletion path is deletion of the whole bank under SPR-032 (approved substantive change).
2. A profile can be archived only if the child's total balance across all its envelopes including archived ones is zero. With non-negative balances this condition is equivalent to a zero balance of each of its envelopes. Before archiving, the priority of due cycles under TIM-002 and final validation under DAT-010 apply.
3. Non-zero funds are not automatically withdrawn, transferred nor written off by archiving. The application communicates the reason for rejection and the parent must perform the necessary financial operations first.
4. Archiving preserves the stable profile ID, its envelopes including the default identity, all financial history, metrics, matching outcomes and links to cycles. Archiving itself creates no financial item or new ledger sequence number.
5. A parent may explicitly restore a profile with the same ID and preserved data. No new child nor a new default "Savings" is established, no substitute opening deposits are created and the default bank schedule is not restored.
6. The availability of actions in an archived profile, preservation of individual envelope states and the impact on an active matching are set by OPR-027.

### OPR-027 — Profile archive as a superior block and termination of matchings

1. An archived profile is a superior read-only state for the child and all its envelopes. Without prior restoration of the profile, its data cannot be changed, its envelopes cannot be established or restored, their settings cannot be edited, financial operations nor corrections cannot be performed and a matching cannot be set. Explicit verified restoration of the profile is a special admissible action.
2. Separate archive states of individual envelopes do not change upon archiving nor restoration of the profile. The default envelope retains its role and own state; archiving the profile is not its separate archiving. An envelope is available for new financial operations and interest only with an active profile and simultaneously its own active state.
3. Before confirming archiving of the profile, the application explicitly warns about final termination of all its still-active matchings with reason `disabledArchivedProfile`. The change of profile state and termination of all these rules are saved atomically. No active matching must remain at an envelope of an archived profile. The original reason of already terminated rules does not change.
4. Termination due to profile archiving (`disabledArchivedProfile`) preserves drawdown, unused budgets and all historical bases just like OPR-025. Archiving itself nor restoration does not return bonuses, does not recalculate old interest and creates no new financial items.
5. An archived profile and its envelopes remain reachable for browsing history and metrics in a separate archive section. Its envelopes are not assessed in new interest cycles. The global bank calendar is not cancelled nor reset by archiving all profiles; evidence of zero cycles under TIM-003 continues to apply.
6. Upon restoration only the profile is activated. Previously separately archived envelopes remain archived; previously active ones will again be available provided the other conditions are met. No new envelopes nor new identities are established and old matchings are not restored. For a further matching a new rule is necessary.

### OPR-028 — Request tokens for ordinary non-financial changes

1. Ordinary parent changes (establishing, editing, archiving and restoring profiles and envelopes, rate changes, establishing, editing and terminating a matching, activation and schedule change) use the one-time request token and the local `request_results` table of TIM-018. Their entry and results are not archived for a lifetime nor transferred by a backup; current domain data, identities, final terminations of matchings and the prescribed financial history remain preserved.
2. A new token is created when the parent opens the form. The confirmed entry is bound to it; opening a form never restores an expired token.
3. At execution the token is verified under TIM-018 point 3 in the same transaction as the change. A stored success returns the original result before a new assessment; a missing token, an invalid signature, another form kind, an expired token or a token issued before the last import means rejection without a data change.
4. All domain changes of the action and its `request_results` row are saved in one database transaction (a profile with its default envelope and related terminations of matchings included). A crash leaves either the unperformed action or the whole change with its result.
5. New ordinary changes respect the common checks of consistency and current life state and the priority of due cycles (DAT-010, TIM-002). A request token, its closing or a no-change saving is not a financial operation and creates no ledger item nor `operationSequence`.

### OPR-029 — New confirmation of a changed non-financial summary

1. Confirmation of an ordinary non-financial change relates to the entered target, the relevant starting values, the affected entities and the displayed impacts. A preview reserves nothing; at final execution the context is verified against the current state.
2. If relevant starting values, scope or confirmed impacts changed, nothing is saved: the application explains the difference and requests a current summary and a new confirmation with a new token. In particular, an old confirmation of archiving must not terminate other or newly arising matchings without new consent.
3. A newly inadmissible action is rejected with an explanation instead of a silent change of target. A change that does not alter starting values, admissibility, scope or impacts does not require new confirmation.
4. Waiting for confirmation does not hold a database transaction nor block the server tick; the final check, the change and the stored result are one transaction (OPR-028 point 4).

### Acceptance examples confirmed so far for operations

- **Remainder into Savings:** A parent enters a child's own deposit of 1 000 Kč and manually allocates 300 Kč to the envelope "Lego" and 200 Kč to the envelope "Bike". The application in the summary before confirmation will show Lego 300 Kč, Bike 200 Kč and Savings 500 Kč marked as the automatically allocated remainder. Provided the other rules are met, a single operation with total own deposits of 1 000 Kč is saved; automatic allocation creates no internal transfer nor another own deposit above the entered sum. Any matching is separated from the own deposit under DAT-010.
- **Excessive distribution:** The total deposit is 1 000 Kč, manual allocations are Lego 700 Kč and Bike 500 Kč. The application will show an excess of 200 Kč and will not allow confirmation. It will not create a negative remainder in "Savings", will not change the total deposit to 1 200 Kč nor itself shorten any allocation. A domain attempt with this entry writes no part of the operation.
- **Zero part creates no item:** For a deposit of 1 000 Kč, a parent enters Lego 300 Kč and Bike 0 Kč. The resulting allocation is Lego 300 Kč and Savings 700 Kč. No zero `CHILD_DEPOSIT` item arises for Bike; the summary will explicitly show the automatic remainder of 700 Kč.
- **Repeated envelope:** For a deposit of 1 000 Kč, the manual distribution contains two allocations into the same envelope "Lego": 300 Kč and 200 Kč. The summary will show Lego 500 Kč and the automatic Savings remainder of 500 Kč. For Lego a single `CHILD_DEPOSIT` item of 500 Kč arises, not two items according to the number of input lines.
- **Manual Savings and automatic remainder:** From a deposit of 1 000 Kč, a parent manually allocates 200 Kč into "Savings" and 300 Kč to Lego. The remaining 500 Kč is added to "Savings". The summary will show Savings in total of 700 Kč, of which an automatic remainder of 500 Kč, and Lego 300 Kč. The own deposit into "Savings" creates a single item of 700 Kč.
- **Negative part is not hidden in the sum:** For a total deposit of 500 Kč, parts Lego 600 Kč and Bike -100 Kč are entered. The entry is rejected whole due to a negative part, even if their arithmetic sum would be 500 Kč. A negative part among several allocations into the same envelope is likewise rejected.
- **Zero total deposit is not a zero part:** A deposit with a total amount of 0 Kč is rejected without an operation and items. An otherwise valid deposit of 0,01 Kč without manual allocations goes whole into "Savings".
- **Bonus is not an own deposit:** A parent deposits a one-off bonus of 100 Kč into an envelope with an active matching 1:1. The balance and bonus metric increase by 100 Kč, own deposits remain the same. A single `PARENT_BONUS` item of 100 Kč arises; no `MATCHING` arises and the matching budget does not change.
- **Zero ordinary actions are rejected:** A bonus of 0 Kč, a withdrawal of 0 Kč, a transfer of 0 Kč and an ordinary correction `d = 0` will end with a validation error without a financial operation.
- **A link does not restrict a correction to the original amount:** An envelope has an own deposit of 100 Kč and a later own deposit of 500 Kč, without further movements. A parent enters a correction of -200 Kč in the own-deposits category with a link to the first item of 100 Kč. Upon meeting the other conditions the correction is admissible: balance and own deposits fall from 600 Kč to 400 Kč. The link only explains the connection and does not change the original 100 Kč item.
- **Correction of a deposit does not return a matching:** Into an originally empty envelope an own deposit of 500 Kč and a matching of 500 Kč from a budget of 1 000 Kč were posted. Without further movements, a parent corrects the own deposit by a correction of -400 Kč. The resulting balance is 600 Kč, own deposits 100 Kč and bonuses 500 Kč. The remaining matching budget remains 500 Kč. A separate subsequent correction of bonuses of -400 Kč may upon meeting the rules reduce the balance to 200 Kč and bonuses to 100 Kč, but neither does it return the budget.
- **Positive correction does not trigger a matching:** An envelope has an active matching. A positive correction of +100 Kč classified into own deposits increases the balance and this metric by 100 Kč, but creates no `MATCHING` item nor changes the budget.
- **Total deposit does not fulfill another envelope's minimum:** Lego has an active matching with a minimum of 500 Kč. From an own deposit of 1 000 Kč, 200 Kč goes to Lego and 800 Kč into "Savings". Lego obtains no matching from this operation because its final own allocation is only 200 Kč.
- **Merged parts and the exact minimum boundary:** Lego has a minimum of 500 Kč and a sufficient budget of an active matching. Allocations Lego 300 Kč and Lego 200 Kč in one deposit operation merge to 500 Kč, so the minimum is fulfillled and any bonus is calculated from the whole 500 Kč. By contrast, two separate deposits of 300 Kč and 200 Kč do not fulfill the minimum, neither one.
- **Coefficient is not a total multiplier:** With an active matching with coefficient 2, a fulfillled minimum and a sufficient budget, an own allocation of 100 Kč creates a parent bonus of 200 Kč. The total increase is 300 Kč. The summary will not mark the rule only as "2×" without explanation that it is two CZK from the parent per one CZK from the child.
- **Exact coefficient and HALF_UP:** Coefficient 1.25 is saved as 125 units. With an own allocation of 100 Kč, the theoretical bonus is 125 Kč. With coefficient 0.50 and an allocation of 1 haler, the theoretical result is 0.5 haler, after HALF_UP 1 haler.
- **Coefficient limits:** Coefficients 0.01 and 10.00 are valid. Values 0.00, 10.01 and 1.234 are invalid and must not be silently changed to another value. Disabling a matching is not saved as a zero coefficient.
- **Whole last day, but not the following midnight:** A matching is set in the zone `Europe/Prague` as valid until 31. 10. 2026. The end is 1. 11. 2026 at 00:00 with offset UTC+01:00, i.e. 31. 10. 2026 at 23:00 UTC. Upon meeting the other conditions, a deposit on 31. 10. at 23:59:59 local time may obtain a bonus, but a deposit exactly on 1. 11. at 00:00 no longer may.
- **Zone change does not shift expiry:** After saving this end, a parent changes the banking zone. `expiresAt` remains 31. 10. 2026 at 23:00 UTC, even if the new local equivalent is not midnight. The specific end is likewise preserved upon updating zone rules.
- **Matching without optional restrictions:** A parent sets coefficient 1.00, but no date, minimum nor budget. The rule has a minimum of 0 Kč, no time end and no budget cap. With its admissible active state and upon meeting money limits, an own deposit of 100 Kč may obtain a bonus of 100 Kč; the application must not replace a missing budget with zero.
- **Zero for a minimum is not zero for a budget:** An explicit minimum of 0 Kč is valid. An explicit budget of 0 Kč is rejected; for an unlimited budget the limitation must be unset. A finite budget of 0,01 Kč is a valid input.
- **Zero bonus does not terminate a rule:** An active matching has coefficient 0.01, a minimum of 0 Kč and a remaining budget of 100 Kč. An own deposit of 0,01 Kč gives after rounding a bonus of 0 Kč. The own deposit is saved, not a zero `MATCHING`; the budget remains 100 Kč and the rule is not terminated due to this rounding.
- **Drawdown is not a corrected bonus metric:** A matching credited in total 500 Kč from a budget of 1 000 Kč. A subsequent correction reduced the bonus metric to 100 Kč. Reconstruction nevertheless determines drawn-down 500 Kč and remaining 500 Kč; it does not return the budget to 900 Kč.
- **Partial bonus exhausts the budget:** An active matching with coefficient 1.00 and a fulfillled minimum has remaining 120 Kč. An own allocation of 500 Kč gives a theoretical bonus of 500 Kč, but the actual bonus is 120 Kč. Upon meeting the other limits, an own deposit of 500 Kč, `MATCHING` of 120 Kč and exhaustion of the rule with a remainder of 0 Kč are atomically saved. Reduction due to the budget is evident in the summary and history.
- **A non-credited bonus has an explanation:** An own allocation of 200 Kč into an envelope with a period minimum of 500 Kč is saved with the reason `belowMinimum` on the deposit item. The actual bonus is 0 Kč and a `MATCHING` item does not arise. A later reduction of the minimum to 100 Kč does not change this historical result.
- **Period check of a matching does not use today's coefficient:** With coefficient 1.00, a bonus of 100 Kč was credited to an own allocation of 100 Kč. Today's coefficient is 2.00. The check uses the stored period coefficient 1.00 and verifies the original 100 Kč; reconstruction creates no further bonus.
- **Increasing a budget does not forget drawdown:** An active rule paid out 500 Kč from a budget of 1 000 Kč. A parent increases the total budget to 1 500 Kč. Identity and drawdown of 500 Kč remain the same and 1 000 Kč remains. A budget of 400 Kč is rejected; a budget of 500 Kč can after corresponding confirmation be saved as immediate exhaustion.
- **Editing another parameter does not shift the end:** A rule has a specific end determined in the original banking zone. After a banking zone change, a parent edits only the coefficient. The original `expiresAt`, date and time context are preserved; the new coefficient applies only to further deposits.
- **Return of time does not revive a terminated matching:** A rule was recognized as expired and termination was saved. The server clock is later set back before its original end. Ordinary operations may continue upon meeting the other rules, but this matching remains terminated. Further bonuses require a new rule with a different ID.
- **Today is valid, yesterday's end is not:** Upon saving on 18. 10. 2026 at 15:00 in the zone `Europe/Prague`, validity until 18. 10. can be set; the specific end is 19. 10. at 00:00. Validity until 17. 10. is rejected. Likewise an originally prepared end that has already occurred at final saving is rejected.
- **A new matching does not overwrite an active one:** An envelope has an active rule A with drawdown of 500 Kč. An attempt to establish B is rejected without a change to A. A parent may edit A, or explicitly terminate it and separately establish B with a new ID and zero drawdown. Cancelling form B will not return the already confirmed termination of A.
- **Creation of the default envelope is atomic:** Upon establishment of a child, either a profile and its single default "Savings", or neither, arise. A profile without a default envelope or two default envelopes must not remain upon repetition of the same request. Initial zeros create no financial item.
- **Renaming does not change the remainder target:** A parent renames the default "Savings" to "Piggy bank". A further undistributed own deposit of 100 Kč goes into the same envelope by its ID; the summary will show "Piggy bank" as the default. Historical items from the time before renaming continue to display "Savings". This envelope cannot be archived or deleted separately.
- **Envelope without a goal and invalid zero:** A default and another envelope may be created without a target amount. A goal of 0 Kč is rejected, but removing a goal is a valid non-financial change. A pure simulator with a hypothetical goal of 0 Kč continues to return fulfillment in 0 weeks under TIM-025.
- **Exceeding a goal is allowed:** An envelope has a goal of 1 000 Kč and a balance of 990 Kč. An otherwise admissible own deposit of 100 Kč increases the balance to 1 090 Kč. The goal is fulfillled, but further deposits and interest accrual are not blocked and any matching remains subject to its own rules. Changing the goal to 500 Kč automatically withdraws no money.
- **Archive and restoration do not change lifetime totals:** An envelope has own deposits of 1 000 Kč, withdrawals of 1 000 Kč and a balance of 0 Kč. A parent archives it. Both metrics remain in its detail and child summaries; the envelope is not offered for financial operations and no correction can be performed in it either. After explicit restoration it has the same ID, history, metrics and zero balance; further operations are available under ordinary rules.
- **Even an unused envelope is not physically deleted:** A mistakenly established ordinary envelope without financial history may upon a zero balance be archived and later restored. The MVP does not physically delete it. For the default envelope, separate archiving is not available either.
- **Restoring an envelope does not restore an old bonus:** An envelope has a balance of 0 Kč and an active matching with paid-out 200 Kč from a budget of 1 000 Kč. After a corresponding warning and confirmation, it is atomically archived and its matching is finally terminated. Paid-out 200 Kč and unused 800 Kč remain in the rule history. After restoring the envelope, no further deposit will use this old matching; a new bonus requires a new rule.
- **A profile with money is not archived:** A child has 0 Kč in the default envelope and 100 Kč in another envelope. Archiving the whole profile is rejected; nothing is automatically withdrawn nor transferred. After an otherwise valid withdrawal of these 100 Kč, the profile can upon meeting the other conditions be archived. Its later restoration will use the same profile and default envelope ID and will preserve lifetime metrics.
- **Restoring a child does not change separate archives:** Before archiving the profile, "Savings" and "Bike" are active and "Lego" is already separately archived; all have a zero balance. After archiving the profile, all are read-only and its still-active matchings are finally terminated. Restoring the profile again makes "Savings" and "Bike" available, but "Lego" remains in the archive. None of the old matchings is revived.
- **Repeated archiving is not a new archiving:** Request Q successfully archived a profile and terminated its then matchings. Repetition of Q only returns this stored result. The parent then restores the profile by a new action and establishes a new matching. A delayed Q still only returns the original result (or, after 30 days, is rejected as an expired token); it does not archive the profile again and does not terminate the new matching.
- **Establishment after a crash without a second child:** Confirmed establishment Q saves a profile, its single Savings and the stored result, but the process ends before displaying success. Repeating Q returns the same IDs. If the crash occurred before the commit, nothing was saved and repeating Q performs it exactly once after current validation. In no branch does a second profile or second Savings arise.
- **A new matching is not included in an old confirmation:** A summary of archiving an envelope explicitly shows termination of active rule A. Before confirming it, the parent terminates A separately in another tab and establishes rule B. The original archiving confirmation now fails the OPR-029 check, because the matchings to be terminated changed; nothing is saved, B is not terminated, and a current summary including B, a new token and a new confirmation are necessary. The separate changes of A and B stay.
- **Financial growth itself does not invalidate renaming:** A parent prepares renaming of an active envelope from "Lego" to "Bike". Before saving, interest is duly credited, but the original name, state and other relevant renaming conditions remain the same. A change of balance itself does not require new confirmation of this pure name change.
- **Merging before rounding a bonus:** One deposit contains two allocations of 1 haler into the same envelope with an active coefficient of 0.50, a minimum of 0 Kč and a sufficient budget. The resulting own allocation is 2 halers and the bonus 1 haler. Two separately rounded bonuses of 1 haler must not arise.
- **A budget can be used before checking the stored amount:** An own allocation of 20 000 000 Kč with coefficient 10.00 gives a theoretical bonus of 200 000 000 Kč. The remaining budget is 100 Kč, so the actual bonus is 100 Kč. With zero initial balance and metrics and upon meeting the other conditions, an increase of 20 000 100 Kč can be saved. The theoretical intermediate calculation alone above the money maximum does not reject the operation; actually saved impacts and their limits are decisive.
- **A transfer is not a withdrawal and does not lead between children:** A transfer between two different envelopes of the same child has impacts under DAT-010 and does not change the withdrawal metric. A transfer from an envelope into itself or into an envelope of another child is rejected; neither one side of the transfer nor a substitute withdrawal and deposit is recorded.

## 4. Import/export, restore and error states

Normative are SPR-001 to SPR-032 and SCH-001 to SCH-010 below; the work procedure and open points are governed by `revision-status.md` (guardrail and handover in §7).

### SPR-001 — Import of the whole bank (single protocol)

1. Import is a parent action that replaces the whole domain data of the bank. It requires fresh password verification (section 6). It is never a merge and never an import of a single child (FR8.7).
2. The parent uploads the backup ZIP. The server reads it under SPR-025 and SPR-026 and fully verifies the candidate (SPR-007, SPR-008, SPR-021, SPR-024, SPR-029, SPR-030 and full domain validation, DAT-013 point 7) separately from the current data. Loading and verifying never change current data. An invalid candidate is rejected with a diagnostic message and nothing else happens.
3. Only after successful verification does the application show a summary (what will be replaced, counts, the date of the last entry of the candidate) and ask for explicit confirmation. The UI offers to download a current backup first and shows this warning: "Do not run this backup concurrently in two server installations — two different histories without merging will arise. Import overwrites the whole target. Merging two divergent banks is not supported." (cs: "Tuto zálohu neprovozujte souběžně ve dvou instalacích serveru — vzniknou dvě různé historie bez sloučení. Import přepíše cíl celý. Sloučení dvou divergentních bank není podporováno.") If a financial operation was posted to the current bank after the summary was shown, nothing is replaced and a new summary is shown.
4. After confirmation the server takes the write lock (UI writes and the tick wait, TIM-021), then in this order: (a) creates a snapshot of the SQLite database file with `VACUUM INTO` (or the SQLite online backup API) in the `snapshots/` directory of the data volume and keeps the latest 3; (b) replaces all domain tables with the candidate, empties `request_results` and replaces `tokenKey` (TIM-018 point 6) in one SQLite transaction; (c) commits and releases the lock. A crash before the commit leaves the original state, after the commit the new state. An interrupted import is never continued automatically; the parent starts it again from the upload.
5. The snapshot is an operator safety net against a bad import, not a backup against loss of the server. It is restored by the operator by replacing the database file (documented in the operations notes). It is taken without any domain check, so it also works on a damaged bank. A parental download of the export is recommended but not a precondition.
6. Import creates no financial item and completes no cycle. After the commit the normal startup check (DAT-012) runs and due cycles are settled by the normal rules (TIM-002, TIM-010). A failing check puts the bank into the read-only "Unverified data" state (DAT-014); the operator may restore the snapshot.
7. Parental accounts and sessions are not part of the backup and are not changed by import (SPR-011). Restoring into a new installation requires creating the first parental account beforehand (section 6, point 10) and signing in.
8. Old open forms and tokens of the replaced bank are rejected, because `tokenKey` was replaced (TIM-018 point 6).

### SPR-002 — Removed

Merged into SPR-001 (snapshot before import). The identifier is not reused.

### SPR-003 — Verified export download (web model)

1. An export counts as saved only after (a) a consistent snapshot under SPR-015, (b) verification of the created file on the server (integrity under SPR-007 and full domain validation as a candidate, DAT-013 point 7), (c) the server sent the whole response without error and (d) the parent confirms in the UI that the file was saved on their device (the server cannot observe the browser's storage).
2. The integrity of the downloaded file is verified by the manifest checksum of the exact bytes of `data.json` (SPR-007), both at creation and at any later import. A damaged file is rejected as a candidate.
3. An error in creating the snapshot, an interrupted or cancelled download or a checksum mismatch means the export is not saved. Mere initiation of the download is not sufficient.
4. The export is non-destructive: it posts no interest and changes no financial data. It is written first into a temporary file, used only after successful completion and verification, and removed after a failed attempt. Lack of space or a crash during the export changes no operational data.
5. A successfully saved export is the precondition of the deletion of the whole bank (SPR-032).
6. Export is offered only for a verified bank (`isReady`, no inconsistency under DAT-014). There is no export of unverified or inconsistent data and no separate diagnostic format.

### SPR-004 — Removed

Removed (no exception is needed: the snapshot is always taken). The identifier is not reused.

### SPR-005 — Removed

Removed (no diagnostic package; the snapshot is a plain file copy). The identifier is not reused.

### SPR-006 — Removed

Removed (no emergency path is needed). The identifier is not reused.

### SPR-007 — Single-file ZIP restore backup with JSON and SHA-256

1. An ordinary restore backup has the form of one unencrypted ZIP file. The same format is used by every export (SPR-003). This provision concretises the original format examples in FR8.3 and FR8.5; an ordinary portable backup is not a direct SQLite snapshot.
2. The archive in the MVP contains two files: `data.json` and `manifest.json`. Both are standard JSON in UTF-8, not JSONC with comments. Images are not part of the backup in the MVP under FR8.4.
3. `data.json` contains portable structured bank data in an export schema independent of the internal database schema. The choice of format itself does not yet determine a complete enumeration of exported data, transfer of login credentials, or in-progress requests.
4. `manifest.json` contains a format designation, its version and an SHA-256 checksum of the exact content of `data.json`. The hashed input is the bytes of the `data.json` file after unpacking, not the compressed bytes of the ZIP archive nor JSON reassembled by the importer. The manifest and compatibility rules are set by SPR-008.
5. The integrity check uses the exact read bytes, without prior reformatting, a change of line endings or new JSON serialization. A checksum mismatch means unsuccessful verification of the file. A match of a checksum does not replace structural and domain validation of content.
6. ZIP is not encryption. A checksum serves to detect accidental damage or incompleteness, not to verify originality or protection against deliberate forgery of consistent content.

### SPR-008 — Manifest, export format version and controlled compatibility

1. The manifest of an ordinary restore backup contains mandatory data `format`, `formatVersion` and `dataSha256`. `format` has the exact value `mfb-backup`. `formatVersion` is a positive integer; the first export format has the value 1. `dataSha256` is SHA-256 under SPR-007 written as exactly 64 lowercase hexadecimal characters `0–9` and `a–f`.
2. The version of the export format is independent of the application version and internal database schema. A mere different application version number is not a reason to reject an otherwise supported backup and is not a substitute for a compatibility check of the export format.
3. Import accepts the current format and only those older versions for which it has an explicitly defined and supported migration. Estimation of compatibility nor universal reading of all past or future versions is not required. At the first release with format 1, this does not create an obligation to support non-existent previous formats.
4. First, integrity of the original data file against the manifest is verified; the checksum must not be silently repaired or verified only over newly serialized migrated content. Migration of a supported older version takes place only in a separate candidate state, without a change to the original file and current operational data. A migrated candidate must subsequently pass a complete check.
5. Migration must preserve historical financial meaning, recorded impacts, stable identities, order and links under approved rules. It must not invent missing history, recalculate old interest or a matching under today's rules nor discard an ununderstood part of data so that the rest seemingly passes. If a defined migration cannot create a complete verifiable candidate state, the backup is not accepted.
6. An unknown or unsupported format version, likewise an unsupported version of a historical calculation under TIM-024 or OPR-017, is rejected as unsupported. The application must not pretend successful verification nor use a default interpretation of version 1. Incompatibility itself does not prove damage to a backup or the current bank.
7. Rejection of an incompatible candidate does not change nor replace current operational data. A parent receives an understandable explanation of an unsupported version; the further procedure must not consist in confirming import of unverified data over a warning.

### SPR-009 — No request history in the backup

1. The backup contains no request history: no activation, schedule-change, rate-change or other control request records and no `controlHistory`. The current configuration (zone, rate period and rates, schedule, next cycle, life states of profiles, envelopes and matchings) is part of the stored state under SPR-021.
2. In-progress or unsuccessful requests, partially filled forms and the local `request_results` table are not exported or imported (TIM-018 point 5). Repeating an old request after an import is rejected under SPR-001 point 8; the parent starts a new action with a new token.
3. Posted financial operations, completed cycles and matching outcomes remain preserved with their original ids; a financial request is still looked up by `operationId` (DAT-010) and a cycle by `cycleId` (TIM-017).

### SPR-010 — Non-transferred working requests

After a successful import, working actions of the replaced bank are not continued: old forms, confirmations and tokens are rejected because the token key is replaced (SPR-001 point 8). The parent initiates a new action over the imported state with a current summary and a new token. This provision must not be used to delete or re-execute posted operations or completed cycles.

### SPR-011 — Parental accounts and non-transferable credentials

1. A regular restore backup does not contain parental accounts, passwords or their hashes, server sessions, the application's `SECRET_KEY`, or other credentials. It does not transfer unlocked parental sessions or device-bound keys. Import of domain data is not a transfer of parental authorization from the source server.
2. In an already configured target installation, import requires a logged-in parental session with fresh password verification according to Part II, Section 6. Existing parental accounts of the target server remain unaffected by import and must not be replaced by data from the backup or removed according to the contents of the imported file.
3. In a new installation, at least one local parental account must be available before import; it is created on the setup page (section 6, point 10). The original accounts of the source server are not required and not transferred for restore. The local access requirement does not replace backup validation or consent to import.
4. The application must not permit operation of the imported bank without completed local login and parental confirmation of the import. The mere existence of a login account alone does not activate the bank.
5. This provision alone does not define the rules of any future biometrics/passkeys. Lifetime of a parental session, write mode, protection against repeated attempts and forgotten password recovery are defined by Part II, Section 6.
6. The portable ZIP backup is the only application mechanism for transferring a bank between installations. Host mechanisms of the Pi (database volume backup, copy of the entire data directory, disk snapshots) are outside the application, are ensured by the operator, and the application neither verifies nor controls them; the recommended operating procedure is a consistent online backup of the SQLite database (for example `VACUUM INTO`/SQLite backup API) copied off the Pi. An installation restored in this way must at startup pass the checks according to DAT-012 and the rules of this specification before it may write; a host copy does not replace candidate validation under SPR-001 for an import performed in the application.

### SPR-012 and SPR-013 — Removed

Import does not establish a new time context, require acceptance of the target server's time, or evaluate historical batch consents: the web version has neither a stored time reference nor batch confirmation (TIM-010). After a successful switch the imported calendar, schedule, `next_cycle` and completed cycles are kept (TIM-007 point 7); cycles that are due are settled automatically in order under TIM-002 and TIM-010 point 4, with the protective boundary taken from the imported completed cycles. Specific binding due dates are preserved under TIM-020. The identifiers SPR-012 and SPR-013 are not reused.

### SPR-014 — Export of stored state without forced back-posting

1. A regular export captures the actually stored state of the bank. It itself neither requires nor triggers prior back-posting of due cycles. Priority of back-posting according to TIM-002 does not apply to the creation of the backup itself; export is not a new financial operation nor a regular non-financial change of the bank domain.
2. Completed cycles included in the exported state remain completed including all their stored impacts. Cycles not yet completed are not completed, skipped, or marked cancelled by export. The backup preserves the valid plan and materials for later continuation according to TIM-017.
3. If the exported state is verified and consistent, a regular export is available even while due cycles wait (for example with the server clock behind, TIM-010 point 3) or after interest was capped (TIM-023).
4. Export removes no stated blockage and changes no rates. It does not authorize regular writes before the relevant conditions are resolved.
5. Availability must not circumvent full validation of the exported contents (SPR-003). Inconsistent or not yet verified data are never exported (SPR-003 point 6).
6. The same rule without forced back-posting applies to every export.
7. A regular export remains a verified parental action according to FR8.6. This provision alone does not suspend other settlement triggers nor determine the exact moment of a consistent snapshot; these continuities require a separate rule.

### SPR-015 — Separate consistent snapshot of a regular export

1. The entire exported set of a regular backup must correspond to one consistent point of the stored state of the bank. Ledger and materials, profiles and envelopes, configuration and matching states, cycle records and plan must not be a mix of different moments.
2. Snapshot capture respects common coordination and atomic changes according to DAT-010, TIM-017, TIM-018 and OPR-028. Domain impacts of an individual financial and non-financial change and cycle completion are in the snapshot either in full or not at all. Non-transfer of a local regular result according to SPR-010 does not permit capturing only part of its domain changes. The same applies to a zero cycle with a plan shift without a financial operation. A snapshot may lie between two separately completed cycles of a multi-week batch; it need not wait for the entire batch.
3. For file creation, an immutable working snapshot is separated. After its separation, operation in the operating bank may continue according to regular checks and rules, without waiting for serialization, compression, storage, or handing over the file. A slow storage provider must not be a reason to block domain writes for the entire duration of a regular export.
4. Changes successfully made only beyond the snapshot boundary are not additionally mixed into this export afterwards and are not part of it. Their existence does not make a previously captured consistent snapshot invalid. A regular backup does not promise capture of state up to the moment of completing file writing.
5. Serialization and complete check of exported contents relate to the same immutable snapshot. Bindings must not, for example, be verified against newer live configuration or newer balances taken over to an earlier ledger. Known unverified or inconsistent materials do not thereby become a valid regular backup according to SPR-014.
6. The consistent boundary includes also non-financial changes and zero cycles. The mere maximum `operationSequence` is therefore not sufficient to prove agreement of the entire exported set. This rule does not require new artificial financial operations nor event sourcing of the entire configuration.
7. Snapshot capture coordination must not hold a database transaction across waiting for the parent or system file selection, nor across writing to external storage. The specific database mechanism for separating a snapshot is an implementation choice while preserving the stated guarantees.
8. This provision addresses regular export. It itself does not permit an export to capture an older state and then newer changes to be subsequently replaced without preservation. Import is governed by SPR-001.

### SPR-016 — Removed

Removed (replaced by the write lock in SPR-001 point 4). The identifier is not reused.

### SPR-017 — Removed

Removed (atomicity is one SQLite transaction, SPR-001 point 4). The identifier is not reused.

### SPR-018 — Removed

Removed (no data generation; tokens are cleared on import, SPR-001 point 8). The identifier is not reused.

### SPR-019 — Removed

Removed (see SPR-001 point 7). The identifier is not reused.

### SPR-020 — Removed

Removed (see SPR-001 point 6). The identifier is not reused.

### SPR-021 — Complete domain contents of the backup

1. `data.json` of a regular restore backup contains the complete portable domain state of one consistent snapshot according to SPR-015. It is not only currently used children, envelopes or rules, nor a selection of the latest financial movements. 
2. All active and archived profiles and envelopes with stable identities and bindings are transferred, including the identity of the default envelope of each profile, current names, labels, optional goals, setting of an individual rate or inheritance, and separate life states of the profile and envelopes. Non-financial configuration of the bank domain is also transferred, in particular the global rate and settlement settings. Import does not restore or re-establish an archived entity.
3. The entire financial history is transferred: all posted operations and their items, stable IDs, `operationSequence` and data needed to return original results (not full original structured submissions of financial operations — those according to DAT-010 are not stored in a financial operation), recorded changes of balances and metrics, types, actual and relevant planned times, notes, period metadata and all historical bindings including correction references. History is not shortened according to current balance or archiving.
4. All matching rules are transferred including finally terminated ones, their stable IDs, belonging to an envelope, stored configuration, final states with reason and time of recording. The matching reason on deposit items (OPR-017) is part of the items. The current state of rules is stored, not replayed from history.
5. The schedule, calendar activation materials and the permanently stored next unfinished cycle are transferred. All completed cycles including zero cycles and cycles without assessed envelopes, complete breakdowns according to TIM-024 (including `capped` and `carryAfter`), bindings to the ledger, identities and planned and actual times are preserved. The stored next cycle is transferred as is (TIM-020); it must not be replaced by a new calculation according to the target server.
6. The backup carries no request history (SPR-009); the current configuration is part of the stored state. Absence of request results is not a defect of completeness of an otherwise valid domain state.
7. The backup contains no time reference, monotonic anchor or time-problem record (SPR-022).
8. A regular `data.json` contains no balances, metrics or budget drawdown totals; they are computed from the transferred items (DAT-001 point 4). Their absence is not an error and no financial correction arises from it.
9. Immutable period amounts are transferred and checked: for example the base of an interest cycle, recorded financial impacts and the matching reason on deposit items. Archive states, final termination of matching, configuration and the binding plan are not omitted from export or estimated according to today's clock.
10. Computing balances from the imported items only sums and verifies stored materials; it does not complete due cycles, does not credit new interest or matching, and does not recalculate history according to current rules. Non-transfer of in-progress actions and credentials according to SPR-010 and SPR-011 remains in force.

### SPR-022 — Non-transferred operating state of the server

1. A regular `data.json` separates the portable bank domain from the local technical state of the server. The root contains only the domain parts of SCH-005.
2. The backup does not transfer the runtime state of the server tick (TIM-021), displayed banners and display markers, working files, progress of running checks, imports or exports, retry counters, nor the `request_results` table (TIM-018, SPR-010).
3. Local state such as `app_state` and `request_results` is not portable.
4. A successful result of a local technical check of the source server is not transferred as confirmation of readiness; the target completely verifies the candidate, computes balances from the imported items and performs the required checks.
5. After a successful import local scheduling is aligned with the accepted bank according to TIM-021; access to the network and volume is governed by the target server.

### SPR-023 — Removed

There is no portable "not activated" state: a bank that was never configured holds no data, so there is nothing to export, and every backup is an activated bank (SCH-005). The identifier is not reused.

### SPR-024 — Strict and unambiguous structural reading of JSON

1. Import of a regular backup uses strict reading of standard JSON in UTF-8 according to SPR-007 and the explicit schema of a supported version. It does not perform tolerant syntax repair, silent type conversions, guessing mandatory data, nor discarding ununderstood content in order for the candidate to pass the check. The same contract applies on export check.
2. Duplicate keys in any object of `manifest.json` or `data.json` are invalid. Neither the first nor the last occurrence may be used. Key equality is judged according to the actual string after decoding JSON escaping; for example `"amount"` and `"\u0061mount"` represent the same key. The check must not be limited only to the document root.
3. Each object accepts only fields defined by its schema for the given supported version. An unknown field, operation type or value of an enumeration type is rejected, not ignored or replaced by a default variant. An unknown or unsupported version of the format or a historical calculation continues to be handled as incompatibility according to SPR-008, not by automatic interpretation of a known version.
4. A missing mandatory field is invalid. The value `null` is permitted only in a field and state where the schema explicitly allows it. Absence of a field, explicit `null`, zero, an empty string and an empty list must not be automatically confused. Optional fields, any explicitly defined meanings of their absence, and conditional obligation according to activation or record type must be described in the schema.
5. A field with integer meaning accepts only an exact integer numeric JSON token without a decimal part and exponent. The number `100` satisfies such notation; `"100"`, `100.0` and `1e2` do not, even if a tolerant parser would convert them to the same value. Permissibility of sign, zero and range is determined by the specific field and its domain rules. Input must not be converted via floating-point numbers, rounded, or truncated.
6. Structural success does not substitute complete domain validation of bindings, history, configuration, life states and planning. Incorrect types and data are not legalized by a corresponding checksum or parental confirmation. A rejected candidate is not switched into operation even partially, and its error itself does not mark the current bank as damaged.
7. Mere order of keys and standard formatting whitespace between tokens does not change the structural meaning of JSON; the schema does not require a single text serialization. The SHA-256 check, however, always uses the original exact unpacked bytes according to SPR-007, without new serialization or normalization. The exact schema of entities, remaining text and time representations and technical limits are completed separately.

### SPR-025 — Limited ZIP profile and safe complete reading of the archive

1. A regular restore backup in the MVP uses an unencrypted single-part ZIP without ZIP64. Permitted are the methods STORED (without compression) and DEFLATE. ZIP64, a split or encrypted archive or another compression method will not be accepted as a supported MVP format; import must not attempt to circumvent or partially load an ununderstood construction. Numerical size and complexity limits are defined separately and this provision itself approves no specific maximum.
2. The archive contains exactly two entries, both regular files in the root with exact names `manifest.json` and `data.json`. Their order is arbitrary. A missing or additional file, a directory entry, a symbolic or other link, or a duplicate entry will be rejected. Even a second `data.json` identical in contents is not permitted.
3. Names are not compared only by the last part of the path and are not normalized to permitted names. For example `../data.json`, `/data.json`, `slozka/data.json`, a variant with a reversed slash or another renaming of the exact root name will not be accepted. The importer must not flatten paths, remove their dangerous parts, or choose one of multiple supposedly corresponding files.
4. The check verifies completeness and internal agreement of the entire archive including the central directory and data needed for unambiguous loading of both entries. Disagreement of names, methods, sizes or other decisive data between ZIP structures must not be resolved by an arbitrary choice of one interpretation. Correct standard data descriptors at DEFLATE are permitted; a size not yet stated in a local header itself is not a reason to consider the file empty or to skip checking of actual contents.
5. Both entries are read completely and their actual unpacking, declared sizes in accordance with the supported ZIP structure, and CRC are verified. A damaged or unfinished archive must not be accepted merely because its beginning could be read. CRC does not replace the SHA-256 of the exact unpacked bytes of `data.json` according to SPR-007 and SPR-008 nor structural and domain validation of JSON. The importer must not ignore the remainder of the archive after finding the first two expected files.
6. Contents are read only as separate working data in space controlled by the application; any working files have application-determined paths. No write may be governed by a path from an embedded archive entry. Reading the candidate must not overwrite private operating files, the original backup, nor files outside the working space. Selection of the archive does not authorize general unpacking of its paths into storage.
7. Checking technical limits must also be based on actually read and unpacked bytes. A small size declared by a header must not circumvent the limit and an untrusted declaration must not force uncontrolled allocation of memory or space. Exceeding a limit or an operating failure of reading does not mean partial success and does not permit switching the candidate. Exact maxima, remaining resource protections and detailed error distinctions will be supplemented separately.
8. The same supported profile and complete checks apply to a regular export and verification. Rejection of a candidate archive will not change the current bank nor itself mark it as damaged.

### SPR-026 — Technical limits of ZIP/JSON and safe rejection

1. For a regular restore backup of the MVP the following technical maxima including boundary values apply. MiB is 1 048 576 bytes and KiB is 1 024 bytes.

   | Quantity | Maximum |
   | --- | ---: |
   | Entire input ZIP including its structures and metadata | 80 MiB = 83 886 080 bytes |
   | Unpacked `data.json` | 64 MiB = 67 108 864 bytes |
   | Unpacked `manifest.json` | 64 KiB = 65 536 bytes |
   | Nesting depth of objects and arrays in each JSON | 32 |
   | One decoded JSON string including a key name, measured in UTF-8 | 64 KiB = 65 536 bytes |

2. The byte limit of an unpacked file includes its entire actual contents, including formatting whitespace and JSON escaping notation. For depth, simultaneously open objects and arrays are counted; a root object or array has depth 1 and each further nested structure adds 1. Depth 32 is permitted, 33 is not. String contents is not another nesting structure.
3. The limit of one string is assessed after decoding JSON escaping according to the number of bytes of its contents in UTF-8, without external quotation marks. It applies to values and key names in both files. It is not a number of characters, UTF-16 units, nor bytes of the original escaped notation. A separate limit of the entire unpacked file applies simultaneously. These technical bounds do not determine the permitted length of user names, labels or notes; their own input restrictions will be supplemented separately and may be shorter.
4. Limits are enforced continuously according to actually loaded and unpacked bytes and during structural reading of JSON, not only according to size reported by the file provider or declared in ZIP. An untrusted length nor finding a long token must not cause uncontrolled allocation of memory or space. Once the byte limits of point 1 are enforced, the unpacked JSON and its object tree may be held in memory, because these limits bound their size; depth and string length may be checked on that tree before anything else uses it. Complete validation and integrity checks according to SPR-024 and SPR-025 remain mandatory for acceptance of the candidate.
5. Exceeding any bound means unsuccessful verification of the entire candidate. The application safely terminates processing, explains the exceeded technical limit, and switches not even part of the candidate. It does not truncate contents, omit older history, nor declare its beginning a valid complete backup. The current bank remains preserved; a too large candidate itself does not prove its damage. An operating failure of reading or lack of resources must not be presented as success nor, without proof, as exceeding a specific bound.
6. A separate compression ratio limit is not introduced in the MVP. Strong compression of repeated legitimate data itself is not a reason for rejection; decisive are the actual byte and structural bounds and other prescribed checks. This rule does not permit uncontrolled unpacking nor disable resource protection according to point 4.
7. The same bounds and manner of their assessment apply to a regular export, a check of its contents. The resulting regular export must not be marked as a supported restore backup if it does not satisfy its own import bounds. The bounds do not limit the growth of operating data (SPR-027). Approval of limits does not authorize deleting or shortening history.

### SPR-027 — No write-capacity cap

1. The application has no ceiling, reserve or warning for the amount of stored history. A family bank produces a few operations per week; the SQLite file stays small for decades, and free disk space is operator responsibility (section 6).
2. The only size bounds are the import input limits of SPR-026. A regular export that exceeds them is not offered as a restore backup; the application shows an error and does not touch the data.

### SPR-028 — Removed

Removed together with the capacity ceiling and import reserve. The identifier is not reused.

### SPR-029 — Profiles and financial operation only after first activation of the calendar

1. The first child and its default envelope may be established only after the first complete setting of the bank has been saved and the calendar activated (SPR-030, TIM-007, TIM-026). The same condition applies to further profiles and envelopes, matching and financial operations. Establishing a profile before activation is rejected without creating anything and never activates a pre-filled calendar.
2. Before first activation the bank holds no domain data at all: no profile, envelope, matching, operation, cycle or configuration. There is nothing to export (the export action is not offered), and a backup always describes an activated bank.
3. An activated bank may have zero child profiles. Absence of children does not remove the requirement of a valid schedule and next cycle; such a bank settles zero cycles without assessed envelopes under the normal rules. Archiving all profiles is not a cancellation of activation.
4. Import validation verifies the content conditions of an activated bank (SCH-005): a candidate without complete configuration, schedule and next cycle is rejected; the importer never invents a calendar, a rate or a zone.
5. First setup must allow activation of the calendar before establishment of the first child. Activation is an explicitly confirmed saving, not a displayed preset or the creation of a local parental account.

### SPR-030 — The first bank configuration arises as an atomic whole

1. The first confirmed bank configuration arises by one atomic saving of the bank zone, the rate period, a valid global rate, a settlement day and local time together with activation of the calendar. The same success includes the moment of activation, the schedule and its first next cycle. A configuration without activation, or activation without any required component, must not arise.
2. Before the first saving the bank has no stored configuration. The wizard may prepare the values only as an unconfirmed draft in the running page; a draft is not stored, not exported and not transferred (SPR-010). An absent configuration must not be confused with a zero rate.
3. The first saving requires complete valid values, parental confirmation and the common checks. The zone is determined under TIM-001, the rate must satisfy TIM-022 and the first due date must be strictly after activation (TIM-007). The preset Sunday 18:00 (TIM-026) alone is not sufficient. The wizard offers the rate period (week, month or year; default week) and pre-fills the working default global rate 0.2 % per week, i.e. 20 units (TIM-022), only for the period week; for month or year the field starts empty. The parent may change it to any valid value; an empty field or silent replacement is not permitted.
4. Cancellation, failure or interruption before the successful atomic saving activates nothing. On interruption after a successful write the original success is retrieved under TIM-018; no second activation arises.
5. A regular backup contains no parental accounts or credentials (SPR-011). Import into an existing installation preserves its parental accounts; import into a new installation requires a previously created local parental account (SPR-001 point 7).
6. An unconfirmed draft is discarded by cancellation, a crash, a restart or an import; a further attempt starts again from the presets (server zone, 0.2 %, Sunday 18:00). Profiles and financial operations are permissible only after activation (SPR-029).

### SPR-031 — Version of the Django schema, prohibited destructive migration and check after migration

1. The operating database has a versioned schema expressed by Django migrations, independent of the version of the export format SPR-008. Every change of models, indexes, or UNIQUE constraints according to DAT-016 and DAT-017 requires a new controlled migration included in the delivered image and a test on representative data (empty bank, bank with history, bank with completed and unfinished cycles) before deployment of the image on the Pi.
2. Destructive restore (deletion of the database and recreation of an empty schema when a migration is missing, a "reset" of the database as a "migration") is prohibited as a substantive guarantee against loss of history. A missing or unsuccessful migration is rejected with an intelligible error; the application must not quietly erase operating data nor present them as an empty installation. The remedy is restoration of a consistent backup by the operator outside the application (SPR-011 point 6) or a repaired image.
3. After a successful migration at startup, the startup check (DAT-012) runs before the first domain write. Migration itself does not recalculate historical interest nor matching according to current rules, does not change `operationSequence` nor identities, and does not create financial items.
4. A restart or migration changes no domain data; the final domain write after migration verifies the request token under DAT-017 point 4.
5. If a complete check after migration fails for ledger inconsistency, DAT-014 applies (read-only mode, restore from a backup or snapshot); if it fails technically (unreadability, interruption), DAT-014 point 7 applies (unverified state, writes suspended). Mere successful structural migration must not be presented as a successful domain check.
6. A start with a database that contains a migration unknown to the running version is refused before anything is changed, with a message that names the migration. The remedy is a version of the application that knows it, or a copy of the database from before the update.
7. Before a start applies migrations to a database that already has some, it stores a consistent copy of the database file in `snapshots/`. If the copy cannot be made, nothing is migrated. The latest 3 copies of this kind are kept, separately from the copies made before an import. It is an operator safety net like the copy of SPR-001 point 5, not a backup against loss of the server.

### SPR-032 — Deletion of the entire bank (approved substantive change, GDPR)

1. The MVP does not provide deletion of an individual envelope/profile or rewriting of history (OPR-024/026). The only deletion path is the "Delete entire bank" (cs: "Smazat celou banku") action in write mode with fresh password verification (Part II, section 6).
2. The condition is a successful export of the entire bank outside the application under SPR-003, or an explicit refusal to download the export with separate consent "I understand that without a backup I will irreversibly lose the data" (cs: "Rozumím, že bez zálohy data nenávratně ztratím"). Earlier general confirmation or closing the dialog is not sufficient. The export must contain the current state of the bank: after any later change, including settled interest, a new export or the refusal is needed. If the export is refused and a financial operation was posted after the summary was shown, nothing is deleted and a new summary is shown.
3. The action deletes the bank's domain data from the operational DB, the `request_results` table, local display markers, working export/import files and the `snapshots/` files on the server, and replaces `tokenKey` (TIM-018 point 6). The server's parent login accounts are not bank domain data and the action does not delete them; they serve for logging in to an empty installation. It does not remove previously downloaded ZIPs outside the server; the summary will explicitly warn about this.
4. After deletion an empty installation without domain data remains; further operation requires new first-time bank setup (SPR-030) or import (SPR-001). The action is final, with no "trash" and no restore without a backup.
5. Granular deletion (only one child/envelope, only history, renumbering `operationSequence`) is not supported: it would violate DAT-002/004/013/015 and the controlling identity DAT-003. The request will be refused with an explanation and an offer of archiving (at zero) or deletion of the entire bank.

### SCH-001 — Absolute time, local time and time zone

1. All absolute points in time in `data.json` are written as integer Unix UTC milliseconds. The value states the number of whole milliseconds since `1970-01-01T00:00:00Z`; leap seconds are not included in the count. The rule applies in particular to `scheduledFor`, `activatedAt`, `actualProcessedAtUtcMs`, `postedAtUtcMs`, `expiresAtUtcMs`, `recognizedAtUtcMs` and `createdAtUtcMs`; the specific obligation of a field is determined by the entity and the schema.
2. An absolute instant must not be written as a string, a decimal number, an exponent or a value with a floating decimal point. Import accepts only an integer JSON numeric token that can be converted to a 64-bit integer without conversion via a floating-point number and satisfies further limits of the given field. All integer time values fit into the 64-bit range: non-negative at most 9 223 372 036 854 775 807. Export writes the value in decimal, without a plus sign, leading zeros or separators; zero is written as `0`.
3. A local calendar date is written as `YYYY-MM-DD` and a local time as `HH:mm` in 24-hour notation with fixed two-digit components. These strings themselves contain no zone or offset and are not an absolute instant. The originally requested local date and time of the next cycle (TIM-005, TIM-006, TIM-020) are stored separately from its `scheduledFor`.
4. A time zone is written as an IANA identifier `Area/Location`, for example `Europe/Prague`, not as an offset. The UTC offset at a zoned or binding scheduled time is written as integer `utcOffsetSeconds`; a positive value means east of UTC. When a new scheduled time is created, the offset is determined according to the rules of the used zone and stored; a later change of zone or rules does not overwrite it.
5. The portable format contains no values of process monotonic measurement nor the identity of a device run; the server keeps no stored time reference (TIM-010).

6. For a zoned scheduled time the relationship between `scheduledFor`, the original local date/time, the zone and the offset is verified. However, for a historical or binding scheduled time it must not be refused merely because newer zone rules would convert it differently; the stored instant and offset take precedence under TIM-020.
7. This provision determines only the representation. It does not change the rules TIM-004 to TIM-006, TIM-010 and TIM-020, does not add a mandatory field to an entity that does not have one under its own rules, and itself determines no maximum time range.

### SCH-002 — Absent values, variants and conditional fields

1. Every object in `data.json` is evaluated according to exactly one explicitly designated schema variant. Fields prescribed by that variant must be present in the object; the schema must not require guessing an omitted field. Optional data are no exception either: if a variant permits their absence, they are written explicitly as `null` or the entire related part is expressed as a separate variant.
2. Structural or conditional absence, where a single value is not sufficient, is expressed by a discriminated variant with a mandatory stable discriminator field. An object contains only fields defined for the chosen variant; fields of another variant are unknown and are refused. A combination of `null` values that permits multiple interpretations cannot be used.
3. A simple optional scalar may be `null` only if this is explicitly allowed in the given field and variant. Here `null` means "not set", not zero, an empty string, an empty list or an invalid value. If a value is set, it must satisfy the usual domain rules.
4. Zero, an empty string and an empty list are not a substitute for absence. They are written only when their concrete meaning is admissible in the given field. An empty list means a genuinely empty collection, not "not specified".
5. Where an already approved rule normalizes absence to a concrete value, that value is stored. For example, an unset matching minimum is stored under OPR-014 as 0 Kč; it is not a sentinel. Conversely, an uncapped budget must not be written as 0, an undifferentiated `null` or a product maximum, but as an explicit variant without a cap.
6. A missing mandatory field, `null` in a field that does not permit it, a value from another variant and an unknown field are structural errors under SPR-024. Import must not fill in a missing datum with a default value, convert `null` to zero, or ignore an unrecognized variant.
7. Export writes exactly one variant including all its fields, discriminator values and explicit `null` values permitted by the schema. This gives an unambiguous form of the object for validation and for the canonical export; key order and escaping will be determined by a following rule.
8. This provision itself determines neither the concrete names of discriminator fields nor the list of variants of individual entities. Those will be added with the root and entities; they must, however, preserve already approved differences, in particular an uncapped budget, rate inheritance, an absent target and final states.

### SCH-003 — Stable identifiers and derived forms

1. A standalone stable identifier in `data.json` is a version 4 UUID in canonical lowercase text notation `xxxxxxxx-xxxx-4xxx-[89ab]xxx-xxxxxxxxxxxx`. It has exactly 36 characters, lowercase hexadecimal characters and hyphens in the prescribed places; it must have correct version 4 and variant bits, a match of a general shape is not sufficient.
2. An identifier is generated as a random UUID v4 no later than before the first attempt at the relevant action. It must not be derived from time, name, amount, order or other content and must not change on export, import, renaming, archiving, restore or repetition of a request.
3. Import accepts an identifier only in this canonical form. It refuses uppercase letters, curly braces, the prefix `urn:uuid:`, missing or extra hyphens, the nil UUID and another UUID version. The form must not be silently normalized to lowercase or padded to a UUID.
4. `cycleId` is not a UUID. It is the decimal writing, without leading zeros, of the cycle's `scheduledFor` (Unix UTC milliseconds), which is unique because each cycle is strictly later than the previous one (TIM-017).
5. The `operationId` of an automatic interest operation has exactly the form `interest:<cycleId>`. The prefix `interest:` is reserved only for this type. Other `operationId`s and identifiers of ledger items, profiles, envelopes, matchings and request tokens are standalone UUID v4s without any further prefix or suffix.
6. A derived form is verified against its components, not merely as a general string. A `cycleId` different from the decimal `scheduledFor`, a missing `interest:` on an interest operation or its use with another operation type are structural errors.
7. Identity is not transferred as a user name. Renaming, a change of order, archiving or restore does not change the identifier; historical links remain under DAT-004 and DAT-013.
8. This provision determines only the form and validation of identifiers. It determines neither their count, visibility in the UI, nor a future identification scheme of another version of the export format.

### SCH-004 — Canonical compact serialization of the export

1. The exporter writes `data.json` as UTF-8 without a BOM, without a final newline and without any spaces, tabs or newlines outside string values. It uses standard JSON, not JSONC.
2. Object keys are written in the order declared by the schema for the given variant, including nested objects. The order is neither alphabetical nor dependent on map iteration; all fields of the variant are present under SCH-002.
3. Strings are written as UTF-8 with minimal escaping: `"` as `\"`, `\` as `\\`, characters U+0008, U+0009, U+000A, U+000C and U+000D with short escapes and other characters U+0000–U+001F as `\u00xx` with lowercase hexadecimal digits. The character `/`, Czech and other non-ASCII characters, U+2028 and U+2029 must not be escaped. Invalid surrogate pairs are an error; a string must not be normalized to NFC/NFD or trimmed.
4. Numbers are written as integer decimal tokens without a plus sign, leading zeros, a fractional part or an exponent; zero is written as `0`.
5. The order of array elements is determined by the schema of the relevant field. Semantically ordered collections use domain order, for example ledger items by `operationSequence`; semantically unordered collections use a stable order by canonical IDs or another explicitly designated key. Export must not depend on the random order of a map or database.
6. This canonical writing is binding for export; however, import does not use it as a condition of admissibility. Import may accept otherwise valid JSON with a different key order or whitespace under SPR-024. SHA-256 is always computed from the original exact bytes; after a successful import the next export will again create canonical writing.
7. Compact serialization must not omit a mandatory field, change the meaning of data, normalize texts, reorder historical items or use substitute values.
8. This provision establishes the serialization wrapper, not the complete list of fields. The root and entities will supplement it; all future fields must be included in this contract.

### SCH-005 — Root of `data.json` and conditional activation

1. The root of `data.json` is a single object: always an activated bank. There is no discriminator and no "inactive" variant (SPR-023, SPR-029).
2. The root has exactly the fields of point 4. The file contains no request history (SPR-009).
3. (Removed. The number is not reused.)
4. The root contains exactly `bankConfiguration`, `profiles`, `envelopes`, `matchingRules` and `operations`. `bankConfiguration` is an object, not `null`; the others are arrays and may be empty. An activated bank without children is valid. Key order on export is determined by the schema.
5. `bankConfiguration` contains exactly `bankZoneId`, `ratePeriod`, `globalRateUnits`, `activatedAt` and `schedule`. `bankZoneId` is a valid IANA identifier, `ratePeriod` one of `week`, `month`, `year` (fixed at activation), `globalRateUnits` an integer within the maximum of that period (TIM-022 point 2), `activatedAt` Unix UTC milliseconds; `schedule` follows point 6.
6. `schedule` contains exactly `scheduleDay`, `scheduleLocalTime`, `nextCycle` and `completedCycles`. `scheduleDay` is an integer 1–7 under ISO 8601 and `scheduleLocalTime` a local time `HH:mm`; the zone is `bankConfiguration.bankZoneId`. `nextCycle` is present and `completedCycles` may be empty. There are no schedule revisions. The forms of the next and completed cycles are bindingly determined by points 14 and 15 of this provision; schedule behavior, scheduled times and calculation continue to be determined by TIM-017 to TIM-020 and TIM-023 to TIM-024.
7. `bankConfiguration.activatedAt` is the activation moment; when no cycle is completed, `nextCycle.scheduledFor` is strictly later than it, and otherwise strictly later than every completed cycle. The current `globalRateUnits` satisfies TIM-022.
8. Local request records of ordinary changes under OPR-028 do not belong to the root.
10. `data.json` contains no own field `format` nor `formatVersion`. The format version is determined exclusively by the manifest under SPR-008; its duplication in the data is not permitted.
11. Import must not fill in a missing field with a default value or ignore an unknown root field. An incomplete configuration is refused under SPR-030 and SPR-029.
12. This provision determines the root wrapper and the conditional presence of parts. Points 16 to 18 of this provision bindingly determine the forms of profiles, envelopes and matching rules. Point 19 of this provision bindingly determines the forms of operations and items. The file `schema/mfb-backup.schema.json` is a binding part of the portable format together with this provision, strict reading under SPR-024 and the domain checks in `tools/validate.py`; the JSON Schema alone without them does not establish bindingness and must not expand or narrow the duties stated here. `tools/validate.py` is a development aid with an explicitly stated scope in the header — its `PASS` is not proof of complete domain consistency nor a test of the application; the application performs full domain validation under DAT-013 point 7. Portable request/result pairs for ordinary changes are not added.

13. (Removed: schedule revisions no longer exist. The number is not reused.)

14. `schedule.nextCycle` has exactly `cycleId`, `requestedLocalDate`, `requestedLocalTime`, `scheduledFor`, `zoneId` and `utcOffsetSeconds`. `cycleId` is the decimal writing of `scheduledFor` under SCH-003. `scheduledFor` are Unix UTC milliseconds, `zoneId` is an IANA identifier and `utcOffsetSeconds` whole seconds under SCH-001; `requestedLocalDate` is `YYYY-MM-DD` and `requestedLocalTime` is `HH:mm`, the original requested local time, while `scheduledFor` with the offset is the actual instant under TIM-005 and TIM-006. The record may already be due; it is not only a future scheduled time.

15. Every completed cycle in `schedule.completedCycles` has exactly `cycleId`, `scheduledFor`, `actualProcessedAtUtcMs` and `rows`. `cycleId` is the decimal `scheduledFor` (SCH-003), `scheduledFor` the planned instant under TIM-020 and `actualProcessedAtUtcMs` the actual processing time under TIM-004, both Unix UTC milliseconds. Every element of `rows` has exactly `childId`, `envelopeId`, `baseHalers`, `rateUnits`, `rateSourceKind`, `interestHalers`, `capped` and `carryAfter`. `baseHalers` is 0 to the monetary maximum under DAT-015, `rateSourceKind` is `global` or `individual`, `interestHalers` a non-negative integer including zero results, `capped` a boolean (TIM-023) and `carryAfter` an integer from 0 to 519 999 below the divisor `D` of the bank's `ratePeriod` (TIM-022 point 4). Domain validation verifies the agreement of a positive result with exactly one `INTEREST` item of the same cycle and envelope, and the calculation from the stored parameters (TIM-024); the form itself does not enforce them. On export, `completedCycles` are sorted ascending by `scheduledFor`; import does not refuse another order.

16. Every profile in `profiles` has exactly `id`, `name`, `archived` and `defaultEnvelopeId`. `id` and `defaultEnvelopeId` are UUID v4s under SCH-003. `name` is a name of 1–30 characters without control characters U+0000–U+001F; trim and emptiness after trim are verified by domain validation under section 5. `archived` is a boolean. Domain validation under OPR-022, OPR-026 and DAT-004 verifies the link of `defaultEnvelopeId` to the default envelope, immutability of the default role by ID and the condition of a zero total on archiving; the form itself does not enforce them. Export sorts `profiles` ascending by the canonical text of `id`; import does not refuse the order.

17. Every envelope in `envelopes` has exactly `id`, `profileId`, `name`, `description`, `targetAmountHalers`, `rateSource`, `archived` and `isDefault`. `id` and `profileId` are UUID v4s under SCH-003. `name` is a name of 1–30 characters and `description` a description of 0–200 characters, both without control characters U+0000–U+001F; trim is verified by domain validation under section 5. `targetAmountHalers` is `null` without a target, or an integer 1 to 9 999 999 999 under OPR-023 and DAT-015. `rateSource` is the variant `inherited` with exactly `type`, or `custom` with exactly `type` and `rateUnits`; `rateUnits` is an integer from 0 to the maximum of the bank's `ratePeriod` under TIM-022 point 2 (schema bound 520 000). `archived` and `isDefault` are booleans. Domain validation under OPR-022, OPR-024 and DAT-004 verifies the link of `profileId` to a profile, immutability of the default role by ID, archiving only at zero and rate inheritance; the form itself does not enforce them. Export sorts `envelopes` ascending by the canonical text of `id`; import does not refuse the order.

18. Every matching rule in `matchingRules` has exactly `matchingId`, `envelopeId`, `coefficientHundredths`, `minDepositHalers`, `budget`, `expiresDate`, `expiresAtUtcMs`, `status` and `createdAtUtcMs`. `matchingId` and `envelopeId` are UUID v4s under SCH-003. `coefficientHundredths` is an integer 1 to 1 000 under OPR-012. `minDepositHalers` is an integer 0 to 9 999 999 999, where 0 means no minimum under OPR-014. `budget` is the variant `uncapped` with exactly `budgetType`, or `capped` with exactly `budgetType` and `totalBudgetHalers`; `totalBudgetHalers` is an integer 1 to 9 999 999 999. `expiresDate` is `null` without a time end, or a date `YYYY-MM-DD` in the range 2000-01-01 to 2100-12-31; `expiresAtUtcMs` is `null` exactly when `expiresDate` is `null`, otherwise a non-negative integer (OPR-013). `status` is the variant `active` with exactly `state`, or `terminated` with exactly `state`, `terminationReason` and `recognizedAtUtcMs`; `terminationReason` is `disabledByParent`, `disabledArchivedEnvelope`, `disabledArchivedProfile`, `expired` or `exhausted` and `recognizedAtUtcMs` is a non-negative integer. `disabledByParent` is a separate manual disabling outside archiving; `disabledArchivedEnvelope` captures the connection with envelope archiving under OPR-025 and `disabledArchivedProfile` the connection with profile archiving under OPR-027. `createdAtUtcMs` is a non-negative integer. Domain validation under OPR-014 and OPR-016 to OPR-021 verifies the link to an envelope, finality without a pause and budget drawdown; the form itself does not enforce them. Strict futurity of the end (OPR-020) is a condition of saving a rule and is not verified in a backup: after the server clock was set back, an edited end may be earlier than `createdAtUtcMs`. Export sorts `matchingRules` ascending by the canonical text of `matchingId`; import does not refuse the order.

19. Every operation in `operations` has exactly `operationId`, `operationSequence`, `postedAtUtcMs` and `items`. `operationId` is a UUID v4 for an ordinary operation, or `interest:<cycleId>` for an interest operation under SCH-003 and TIM-017 point 7; the prefix `interest:` is reserved and another operation must not use it. `operationSequence` is a positive integer under DAT-013, `postedAtUtcMs` are Unix UTC milliseconds of actual posting under TIM-004. `items` is a non-empty array of items of one atomic operation under DAT-010. Every item has exactly `itemId`, `operationId`, `childId`, `envelopeId`, `envelopeNameAtTime`, `type`, `balanceDeltaHalers` and `note`. `itemId`, `childId` and `envelopeId` are UUID v4s under SCH-003. `envelopeNameAtTime` is a historical name of 1–30 characters without control characters U+0000–U+001F under DAT-004. `note` is a note of 0–200 characters without control characters U+0000–U+001F; trim is verified by domain validation under section 5 and immutability under DAT-002. `type` is `CHILD_DEPOSIT`, `PARENT_BONUS`, `MATCHING`, `INTEREST`, `WITHDRAWAL`, `TRANSFER` or `CORRECTION`. `balanceDeltaHalers` is an integer in the range ±MAX under DAT-015; the value `0` is not admissible (OPR-007). Type `MATCHING` has exactly additionally `matchingId` and `sourceDepositItemId`; type `CHILD_DEPOSIT` has either neither or both of `matchingId` and `matchingReason` (OPR-017), where `matchingReason` is `inactive`, `expired`, `belowMinimum`, `exhausted`, `zeroNoItem`, `capped` or `applied`; type `INTEREST` has exactly additionally `cycleId`. Type `CORRECTION` has exactly `correctionCategory`, which is `ownDeposits`, `bonuses`, `interests`, `withdrawals` or `none` under DAT-003. `correctionRefItemId`, `matchingId`, `sourceDepositItemId` and `cycleId` have the form of a UUID v4, respectively `cycleId` under SCH-003. Domain validation under DAT-004, DAT-006, DAT-010, DAT-013, DAT-015, TIM-003, TIM-024, OPR-001 to OPR-009 and OPR-016 verifies links to a profile and envelope, canonical order, transfer counterparties, agreement of interest with the cycle and breakdown, admissibility of a correction and trim; the form itself does not enforce them. On export, `operations` are sorted ascending by `operationSequence` under SCH-004 point 5; import does not refuse another order.

20. (Removed: there are no matching evaluation records, OPR-017. The number is not reused.)

### SCH-006 — Removed

The source time summary is removed from the portable format together with the time reference (TIM-010). The identifier is not reused.

### SCH-007 — Removed

The common control-history envelope is removed from the portable format together with the request history (TIM-018, SPR-009). The identifier is not reused.

### SCH-008 — Removed

The historical activation record is removed; activation is represented by `bankConfiguration.activatedAt` and the schedule (SCH-005). The identifier is not reused.

### SCH-010 — Removed

The schedule-change record is removed from the portable format; the current schedule and its next cycle are part of the stored state (SCH-005, TIM-009). The identifier is not reused.

### Acceptance examples confirmed so far for the portable schema

- **Summer zoned scheduled time:** The bank zone is `Europe/Prague` and the planned scheduled time is Sunday 18. 10. 2026 at 18:00 local time. Because daylight saving time applies with a UTC+2 offset, `scheduledFor = 1792339200000` (16:00 UTC), `utcOffsetSeconds = 7200`, the local date `2026-10-18` and the local time `18:00` are stored.
- **Winter scheduled time with the same local time:** After the transition to winter time, Sunday 1. 11. 2026 at 18:00 in the `Europe/Prague` zone is earlier by the UTC+1 offset. `scheduledFor = 1793552400000` (17:00 UTC) and `utcOffsetSeconds = 3600` are stored; the local time remains `18:00`, but the absolute instant differs.
- **Rejected textual and floating-point times:** The values `"1792339200000"`, `1792339200000.0` and `1.7923392e12` are refused as absolute time even if a tolerant parser converted them to the same number. The local time `18:00:00` is also refused under this rule; the format is `18:00`.
- **An uncapped budget is not zero:** A matching with an uncapped budget is written as the variant `uncapped` with exactly `budgetType`; a matching with a final budget as the variant `capped` with `budgetType` and a positive `totalBudgetHalers`. Writing `capped` with zero nor `uncapped` with a numeric remainder is not admissible.
- **Rate inheritance is not 0 %:** An envelope without an individual rate uses the variant `inherited` with exactly `type`. An explicit individual rate of 0 % is a separate variant `custom` with `type` and `rateUnits = 0`; `null` or zero must not come to mean inheritance.
- **An absent target is not zero:** An envelope without a target has `targetAmountHalers = null`, while an actual target is written with a positive amount. A target of 0 halers is refused even though a pure simulator supports a hypothetical target of 0 under TIM-025.
- **An empty list is not absence:** An activated bank without children may have an empty list of children; it is written as `[]`, not as `null` or an omitted key. An empty list here means the actual state "no profiles", not "not specified".
- **A valid identifier:** `4f3c09a2-1271-4fb1-acb6-d7be321be499` is a canonical UUID v4 with lowercase letters and correct version and variant bits. It may denote a profile, envelope, matching or request token.
- **A derived cycle and interest:** A cycle with `scheduledFor = 1783872000000` has `cycleId` exactly `1783872000000`. Its positive interest operation has `operationId` `interest:1783872000000`; a separate item or another operation must not use the `interest:` prefix.
- **Rejected UUID forms:** `4F3C09A2-1271-4FB1-ACB6-D7BE321BE499`, `{4f3c09a2-1271-4fb1-acb6-d7be321be499}`, `urn:uuid:4f3c09a2-1271-4fb1-acb6-d7be321be499`, `4f3c09a2-1271-7fb1-acb6-d7be321be499` and `00000000-0000-0000-0000-000000000000` are refused; import must not normalize them or replace them with another ID.
- **A derived form must match:** `cycleId` `1783872000001` on a cycle whose `scheduledFor` is `1783872000000`, or an interest operation `interest:` referring to a non-existent cycle, is refused even if the general textual form looked like an identifier.
- **Canonical writing without spaces:** An illustrative object with fields in schema order is written as `{"name":"Příliš žluťoučký kůň","amountHalers":100}`. There is no space between the colon and the value nor after a comma, there is no newline at the end and the file does not start with a BOM.
- **Czech remains UTF-8:** Export writes the string `Příliš žluťoučký kůň` directly in UTF-8, not as a sequence of `\u` escapes. The address `https://example.test` is written without escaping slashes.
- **Input may be non-canonical:** Import may accept otherwise valid JSON with spaces and a different key order if it satisfies the schema. SHA-256 is verified from these original bytes; a subsequent export creates canonical writing without spaces.
- **Ledger order is not alphabetical:** Ledger items are sorted on export by `operationSequence`, not by UUID, envelope name or timestamp. A random order from a database map is not admissible.
- **Activation without children:** An active root has `bankConfiguration` with a zone, global rate, `activatedAt` and `schedule` with `scheduleDay`, `scheduleLocalTime`, `nextCycle` and empty `completedCycles`. `profiles` and `operations` may be `[]`; the bank is nevertheless validly activated.
- **Incomplete activation is not repaired:** An active root without `nextCycle` or with `bankConfiguration: null` is refused. Import must not fill in a missing activation or schedule according to another bank, the current server zone, or default values.
- **The version is not in the root:** A candidate with a root field `formatVersion` is refused as an unknown field. Version `1` is read from the manifest and need not be repeated in `data.json`.
- **Activation before the first cycle:** An activation stores `Europe/Prague`, a rate and Sunday 18:00. `activatedAt = 1792339080000` corresponds to 18. 10. 2026, 17:58 local time. The next cycle has `scheduledFor = 1792339200000` (18:00 on the same day), `requestedLocalDate = 2026-10-18` and `requestedLocalTime = 18:00`; the derived `cycleId` is `1792339200000`.
- **First cycle in a DST gap:** For a schedule of 02:30 and the spring shift on 29. 3. 2026, `requestedLocalTime = 02:30` is stored, but `scheduledFor = 1774747800000` corresponds to 03:30 local time with a UTC+2 offset. A single cycle arises, not a second scheduled time.
- **The first cycle must not be before activation:** If `nextCycle.scheduledFor` of a bank with no completed cycle is not strictly later than `activatedAt`, the candidate is refused. Import must not shift the scheduled time.
- **DST on a schedule change:** A new local time of 02:30 may have its next cycle shifted to 03:30; `requestedLocalTime` remains 02:30 and `scheduledFor` corresponds to the actual scheduled time. A single cycle arises.
- **Repeated deposit by operationId:** A deposit of 1 000 Kč (300 Lego + 200 Bicycle + 500 Savings) is posted with the operationId of its form. Submitting the same form again returns the original operation and changes nothing.

### Acceptance examples confirmed so far for data management

- **An invalid candidate does not delete the current bank:** The current bank has a child with a balance of 1 000 Kč. The selected backup shows a transfer without a counterpart on separate checking. Import is refused without clearing or replacing the current bank; a candidate error itself does not mark the current ledger as inconsistent.
- **Snapshot before import:** After confirmation the server first copies the SQLite database to `snapshots/` (latest 3 kept) and only then replaces the data. If the import fails or the bank turns out wrong, the operator restores the snapshot file. The snapshot works even when the current ledger is damaged, because no domain check is needed to copy a file.
- **Crash during import:** The process ends before the commit of the replacement transaction. After restart the original bank is intact and the import is not continued; the parent uploads the file again. After the commit, the new bank is the accepted state.
- **An old form after import:** A deposit form opened before an import is rejected after it, because import replaced the token key; the parent opens a new form over the imported state.
- **Replacement is not a merge nor an advance reset:** The current bank contains profile A, a verified candidate backup profile B. After confirmation, the snapshot and the controlled replacement, the operational bank is the candidate content with profile B, not merged A and B. Before candidate verification and the snapshot, the original bank is not cleared into an empty application.
- **The actual content of the data file is hashed:** A valid backup contains `data.json` and a corresponding SHA-256 in the manifest. If only a formatting space in `data.json` changes without updating the sum, the integrity check fails even though the JSON after loading represents the same object. The importer must not hide the change by new serialization before verification.
- **A correct checksum does not legalize wrong history:** An archive has a matching SHA-256 but the data contain a transfer without a counterpart. The integrity wrapper passes, but domain validation refuses the candidate and does not replace the operational bank.
- **A newer application is not automatically a newer format:** A backup was created by another application version, but its export format 1 and all versions of stored calculations are supported by the importer. The application version difference itself does not block import; the candidate must nevertheless pass all checks.
- **An unknown version is not presumed damaged bank:** A manifest states format 2, which the given importer does not support. The candidate is refused as unsupported, without partial import and without marking the current bank as damaged. Nor can an unknown version of a time-based interest or matching calculation be silently interpreted as version 1.
- **Migration only separately:** A future importer has a defined migration of format 1 to its current format. It verifies the original checksum, migrates a working candidate copy and checks it completely. On failure it does not overwrite the source archive, the current bank or the original financial amounts.
- **A complete bank without an archive of ordinary requests:** A valid activated bank contains profiles, envelopes, current rates and matching rules and all prescribed financial and cycle records. It contains no request/result of their ordinary creation, renaming or archiving. Their absence does not prevent validation and import; the state is not estimated by replaying changes and invented results are not added.
- **A started withdrawal is not performed after import:** The original bank has a started, not yet posted withdrawal of 500 Kč. After successful restore of another backup this request itself is neither restored nor posted over the imported balance. If the parent wants to perform a withdrawal, they create a new action with current summary and confirmation.
- **An ordinary restart is not an import:** A deposit Q was successfully posted in the existing bank, but the process ended before displaying the result. Without import, after restart the same ID Q is used and the original success is looked up under DAT-010. SPR-010 neither prohibits this procedure nor requires creating a second deposit.
- **Import does not change a local parent account:** The source server used a different parent-account password than the already configured target installation. An ordinary backup contains no source password nor verification hash. Import requires verification with the target password and after restore this local parent account remains valid.
- **A new installation gains its own access:** A parent restores a bank into a new installation. They need not enter the original source server parent-account password, but before restore they create a new local parent account on the setup page. Until local security is completed, the imported bank must not enter operation.
- **Three cycles without a special import safeguard:** After import exactly 3 unfinished cycles are due. After the startup check they are settled in order without any parental approval (TIM-010 point 4).
- **Interest at the limit does not block export:** An envelope is near the DAT-015 maximum, so the last cycle credited clamped interest with `capped = true` (TIM-023). The bank is consistent and a regular export is available.
- **A zero cycle cannot be captured halfway:** Export overlaps in time with completion of a zero cycle cycle T. A snapshot contains either unfinished cycle T as the next cycle, or completed cycle T and next the next cycle. An identical maximum `operationSequence` before and after a zero cycle does not authorize mixing its completion with the old schedule.
- **Source checking and tick are not target authorization:** A source successfully checked data before export and its tick read a valid schedule. The target application nevertheless verifies the whole candidate and its tick will continue to be based on the accepted schedule in the DB. A missing transferred tick-run ID is not a backup error and an identical application version does not authorize skipping checking.
- **Two semantically identical keys are not the last valid value:** An object contains `"amount": 100` and `"\u0061mount": 200`. Even with a correct SHA-256 it is refused because of a duplicate key; the importer selects neither 100 nor 200. The same rule applies inside nested objects.
- **An integer field is not tolerantly converted:** A schema requires an integer in halers. Writings `"100"`, `100.0` and `1e2` are refused instead of conversion to 100 halers. The writing `100` itself may structurally pass, but must still satisfy the range and other rules of the given field.
- **A second data file is not ignored:** An archive contains valid `manifest.json` and `data.json` and after them another `data.json` or a further file. Even if the first pair agrees under SHA-256, the archive is refused because of an inadmissible inventory. The importer must not consider processing after the first two items successfully completed.
- **A path from an archive overwrites nothing:** A candidate contains an item `../data.json` or `slozka/data.json`. Import is refused; the name is not changed to admissible `data.json` and a file is not created at a path determined by the archive. The current bank and files outside the separated working space remain untouched.
- **Ordinary DEFLATE with a descriptor is supported:** A correct single-part ZIP without ZIP64 contains exactly two prescribed files whose DEFLATE writing uses standard data descriptors. This construction itself nor the opposite file order is a reason for refusal. The archive must nevertheless pass complete structural checking, verification of actual sizes, CRC, SHA-256 and JSON and domain validation, and satisfy numeric limits under SPR-026.
- **An exact byte boundary and the first extra byte:** An otherwise valid `data.json` of exactly 67 108 864 uncompressed bytes does not exceed its own size limit. At 67 108 865 bytes the candidate is refused even if the ZIP is under 80 MiB and the manifest contains a correct SHA-256. Likewise its own ZIP boundary of 83 886 080 bytes and manifest 65 536 uncompressed bytes are admissible, but the first further byte is not. Fulfilling one limit does not substitute for other checks.
- **A header does not bypass the actual limit:** An archive declares a small `data.json`, but on reading more than 64 MiB of uncompressed data arises. The importer ends verification without uncontrolled further decompression or allocation according to the declaration; it accepts nothing from the candidate and does not change the current bank. A ZIP-data mismatch cannot be legalized even with smaller content.
- **Depth and decoded length are measured separately:** Depth 32 itself does not violate a technical limit, depth 33 is refused even in a small file. A string with 65 536 letters `a` does not exceed its own length limit even when each letter is written as `\u0061`; nevertheless the size of the whole file and its schema still apply. At 65 537 decoded letters a string is refused without truncation. An admissible technical length itself does not legalize an overly long user name under its future input rule.
- **High compression itself does not matter:** An otherwise valid complete backup has a high compression ratio because of repeating data, but actual sizes, depth and strings remain within limits. The ratio itself is not a reason for refusal; the candidate must nevertheless pass CRC, SHA-256 and complete structural and domain validation.
- **A fork is not merged:** The same ZIP is restored in installations A and B. On A a deposit, on B a withdrawal → two divergent histories without merging. Import of B into A overwrites A in full with B state (after a snapshot of A); a deposit from A remains only in the A backup. Summaries warn beforehand about parallel operation (SPR-001 point 3).
- **Deletion of the entire bank after export (SPR-032):** A parent mistakenly established "Test" and wants deletion. Individual deletion is refused with an offer of archiving (at zero) or deletion of the entire bank. On deletion of the entire bank after successful export download, bank domain data, local operational counters and working files on the server are deleted; server parent login accounts remain and previously downloaded ZIPs outside the server remain. Granular deletion nor renumbering `operationSequence` is performed.
- **The first child requires an already activated calendar:** A parent has a stored local parent account, but has not yet activated the settlement calendar. A request to establish a child is refused without a profile and without a default envelope, even if all balances were to be zero. The application may offer to complete setup; it must not secretly store a prefilled Sunday 18:00 instead.
- **An activated bank without children is not an empty calendar:** A parent stores the first complete settlement setting and does not yet establish a child. The bank already has a valid calendar and next cycle. If other conditions are fulfillled, a later due cycle may complete with an empty breakdown without a financial operation; its completion and next schedule are stored atomically. A child count of zero does not annul the calendar.
- **A drafted rate is not stored bank configuration:** A parent has a separately created parent account and in an unfinished wizard prepared a rate of 2 % and a day and time. Until the parent confirms complete setup, no bank configuration exists and there is nothing to export (SPR-029 point 2). The parent account is not bank data.
- **Interruption of first setup leaves no half activation:** On storing the first configuration the process ends. After recovery there is either the whole state before setup without confirmed bank configuration, or the whole stored configuration with rate, zone, schedule, activation and next cycle. The original local parent account remains in both cases. Repetition of an already successful request creates no second activation.
- **A missing active rate is not filled in with zero:** A candidate has declared activation, a schedule and next cycle, but has no mandatory global rate. It is not accepted with default 0 % nor treated as an unconfigured bank. By contrast, an explicitly stored valid global rate of 0 % is not a missing datum.
- **Complete first storage establishes no interest for the wizard:** A parent prepares setup for several days and only then stores it in full successfully. Activation occurs only by this success and the first scheduled time is strictly after it. No cycles arise for the preparation period and the calendar is not established retroactively to creation of a parent account, or first opening of the wizard.
- **A preset of 0.2 % is not a confirmed rate:** A wizard prefills 0.2 % weekly (20 units). A parent leaves it before confirmation or changes it to another valid value under TIM-022; an empty field is refused without silent substitution. Only atomic storage under SPR-030 establishes an operational rate, schedule and next cycle. The preset is never exported or imported as configuration.
- **Lack of space on export does not change data:** Writing a backup fails on a full storage. The operational bank remains unchanged and an unfinished temporary file is never presented as a backup. A parent frees space or chooses another location and repeats export; history is not deleted because of space.
- **A configuration defect with healthy history:** A candidate contains an envelope referring to a non-existent profile, otherwise history is consistent. Validation refuses the candidate without changing the current bank and without marking it as damaged. For operational data the reading-with-marking-and-restore path is followed, not guessing a missing link.
- **A refused configuration edit changes nothing:** A parent edits an envelope's individual rate to 101 % (10 100 units, above TIM-022). Storage is refused with an explanation without changing rate, drawdown or history; the original configuration remains operational. A parent enters a new valid value with a new summary and confirmation under OPR-029.
- **A cancelled export changes nothing:** A parent cancels storing an ordinary backup. No file presented as a backup arises and the bank continues normally; a further export captures a new consistent snapshot.

## 5. Input limits and passage through the first setup (approved 4.1a–d)

This section is normative for the stated limits and passage. Other limits (money DAT-015, rate TIM-022, coefficient OPR-012, technical limits SPR-026) remain in their provisions. The technical maximum of 64 KiB according to SPR-026 is not a user limit.

| Input | MVP limit | Rules |
| --- | --- | --- |
| Profile name and envelope name | 1–30 characters after trim | Empty or whitespace-only is invalid; control characters U+0000–U+001F are invalid; duplication is allowed, identity is the ID according to DAT-004; historical names in history according to DAT-004 |
| Envelope label and operation or correction note | 0–200 characters after trim, empty allowed | Control characters U+0000–U+001F are invalid; no uniqueness requirement; immutability of the note after posting according to DAT-002 |
| Number of profiles and envelopes | No explicit maximum | Governed only by lifecycle status (archiving at zero OPR-024 and OPR-026); history is not shortened |
| Global and individual rate | 0–100 % per week, 0–400 % per month or 0–5 200 % per year (period chosen once in the wizard), step 0.01, preset 0.2 % per week (20 units) | Exact rules TIM-022; empty field invalid, no silent replacement; the preset itself does not activate (SPR-030 point 3) |
| Schedule day, time and zone | Full choice: day Monday to Sunday, time `HH:mm`, IANA zone `Area/Location` | Preset Sunday 18:00, otherwise no narrower list (TIM-026 point 4); verification according to TIM-001 and TIM-005 to TIM-007 |
| Matching expiry date | `YYYY-MM-DD` from 2000-01-01 to 2100-12-31 | Separately, when saved it must be strictly in the future according to OPR-020; stored moment and context according to OPR-013 |
| Parent account password | min. 10 characters; prohibition of common passwords | Only an Argon2id hash of the account is stored; not transferred by backup (SPR-011); a new installation creates its own parent account before operation |

Standard passage through the first setup: the parent creates the first parent account on the setup page (outside the bank's domain data, section 6 point 10) and is signed in by it, the wizard offers a selectable IANA zone, pre-selected from the zone detected in the container (the `TZ` environment variable or `/etc/localtime`; if none is configured the container reports UTC, so the operator is expected to set `TZ` or change the selection) and the parent must explicitly confirm the zone, 0.2 %, Sunday 18:00, any adjustments take place in the running wizard and atomic confirmation of the entire configuration with activation and next cycle occurs according to SPR-030; then the first child can be created with a default envelope according to SPR-029. If the first account has already been created and the bank has not yet been activated, resumption of the wizard continues by signing in to this account; an unconfirmed draft bank configuration is not saved and after an interruption it starts again from the presets. Instead of first setup, a not-yet-activated installation may import a backup under SPR-001; the imported bank brings its own configuration and calendar, and nothing is inferred.

Input normalization and error-message structure (normative, authoritative for UI validation; domain limits remain in DAT-015, TIM-022, OPR-012 and OPR-020):

1. Texts (profile/envelope name, label, note): first trim leading and trailing whitespace including NBSP; length is measured only after trim. Internal spaces are preserved. Control characters U+0000–U+001F are forbidden anywhere in the input including line breaks; inputs are single-line.
2. Numeric inputs (rate, money amounts and goals, coefficient): trim → removal of all internal whitespace including NBSP (spaces are tolerated as a thousands separator) → for money amounts and goals on an English page, removal of commas that separate thousands → replacement of the comma with a dot, at most one decimal separator → strict form with at most 2 decimal places → exact conversion (rate to units, money to halers, coefficient to hundredths) → range check. A minus sign is not removed: for inputs that must be non-negative, a negative value is invalid (OPR-005). An empty input is invalid and is never replaced by a preset or zero. Commas separate thousands only if the whole number has the form of one to three digits not starting with zero, then one or more groups of a comma and exactly three digits, then optionally a dot and one or two decimal places. In any other input a comma is the decimal separator, so `1,50` is 1.50 in both languages. On a Czech page, and in a rate or coefficient in either language, `1,000` is invalid. The page's language here is the UI language (LOC-003) of the request that submits the form.
3. Time `HH:mm`: after trim, strict form two digits, colon, two digits, range `00:00`–`23:59`; internal spaces and seconds are invalid. The meaning of a non-existent or ambiguous time is determined by TIM-005 to TIM-006, not by format validation.
4. Expiry date: after trim, strict `YYYY-MM-DD`, a calendrically existing date, range 2000-01-01–2100-12-31; when saved, additionally a strictly future end according to OPR-020. Zone: form IANA `Area/Location` existing in the system database (TIM-001).
5. Parent account password: at least 10 characters measured by Unicode code points of the submitted password; the password is not changed by trimming or normalization and must match in both entries when creating/changing. Control characters U+0000–U+001F are forbidden. A common password is rejected by the validator according to section 6. This item does not concern domain data or the portable format (SPR-011).

6. No silent trimming or replacements: an invalid or imprecise value is not rounded, not trimmed to a minimum/maximum, not shortened and not replaced by a preset. The summary before confirmation always shows the normalized value; only the confirmed value goes to domain validation (DAT-011, OPR-029).
7. Structure of the error message (exact texts are not standardized): reason for rejection + what remains (nothing was saved, no partial write, the previous saved value persists) + link to the action (which field to fix, which summary to display).
8. Unified template "available vs. required" (cs: "dostupný vs. požadováno") (normative structure, exact texts are not standardized): "Cannot perform {operation} {X} Kč {to envelope / from envelope}: available balance {A} Kč, requested {B} Kč. {Nothing was saved / the entire operation was not saved.} {Reduce the amount to at most {A} Kč / select another envelope / see {summary/banner}. Loans are not supported.}" (cs: "Nelze provést {operace} {X} Kč {do obálky / z obálky}: dostupný zůstatek {A} Kč, požadováno {B} Kč. {Nic se neuložilo / celá operace se neuložila.} {Snižte částku na nejvýše {A} Kč / vyberte jinou obálku / viz {souhrn/banner}. Půjčky nejsou podporovány.}") For the DAT-015 limit: "… would exceed the limit 99 999 999,99 Kč (envelope balance)." (cs: "… překročilo by limit 99 999 999,99 Kč (zůstatek obálky).") For the archive: "… envelope/profile is archived (read-only, OPR-024 to OPR-027)." (cs: "… obálka/profil je archivován (pouze čtení, OPR-024 až OPR-027).") Example: a withdrawal of 1 500 Kč from 1 000 Kč → "Cannot perform withdrawal of 1 500 Kč: available balance 1 000 Kč, requested 1 500 Kč. Nothing was saved. Reduce the amount or select another envelope." (cs: "Nelze provést výběr 1 500 Kč: dostupný zůstatek 1 000 Kč, požadováno 1 500 Kč. Nic se neuložilo. Snižte částku nebo vyberte jinou obálku.")

| Input | Rule | Message structure |
| --- | --- | --- |
| Profile/envelope name | 1–30 characters after trim; control characters U+0000–U+001F forbidden; duplication allowed, ID decides (DAT-004) | reason (empty / too long / prohibited character) + nothing was saved + fix the name field |
| Label/note | 0–200 characters after trim, empty allowed; control characters forbidden; immutable after posting (DAT-002) | reason (too long / prohibited character) + nothing was saved or shortened + shorten or fix the field |
| Rate | normalization according to point 2; exactly ≤2 decimal places; 0–100 % per week, 0–400 % per month or 0–5 200 % per year; individual 0 % valid (TIM-022) | reason (invalid form / out of range / imprecise) + nothing was saved or rounded + fix the rate field |
| Money amount and goal | normalization according to point 2; exact halers; range and positivity according to DAT-015 and OPR-005/007 | reason (invalid form / out of range / zero or negative where impermissible) + the entire operation was not saved + fix the amount |
| Matching coefficient | normalization according to point 2; exactly ≤2 decimal places; 0.01–10.00 (OPR-012) | reason (invalid form / out of range / imprecise) + nothing was saved + fix the coefficient field |
| Schedule time | strict `HH:mm` 00:00–23:59 after trim | reason (invalid form) + the schedule did not change + fix the time field |
| Expiry date | strict `YYYY-MM-DD`, existing date, 2000-01-01–2100-12-31 + strictly future when saved (OPR-020) | reason (invalid form / out of range / end already past) + the rule was not saved + fix the date field |
| Password | too short / common password / mismatch of the two entries | reason + the account password did not change + enter again |

Approved examples for section 5:

- **Empty name after trim is rejected:** Envelope name `"   "` is evaluated as empty after removal of leading and trailing whitespace and rejected without saving. A name with a control character is rejected the same way.
- **Duplicate name is not a collision:** Two envelopes of the same child may have the same name; each has its own ID and history according to DAT-004. The application distinguishes them by period context, not by prohibiting the write.
- **A long note is not saved shortened:** A note with 201 characters is rejected in full; the application must not silently shorten it to 200 or split it.
- **Matching expiry date outside the range is rejected:** Matching expiring on 1999-12-31 or on 2101-01-01 will not be saved, even if it would be strictly future when saved. The calendar range and rule OPR-020 decide.
- **Comma, dot and spaces mean the same:** Input of the rate `1,25`, `1.25` and also ` 1,25 ` is normalized to 125 units; input of the amount `1 000,50` to 100 050 halers. The summary before confirmation will show the normalized value; only the confirmed value goes to domain validation.
- **A comma between thousands on an English page:** The amounts `1,000`, `1,234.50` and `12,345,678` are normalized to 100 000, 123 450 and 1 234 567 800 halers. The amounts `1,00,000`, `1000,000`, `0,500` and `,000` are rejected, and `1.000` is rejected in both languages. On a Czech page `1,000` is rejected; it is saved neither as 1 Kč nor as 1 000 Kč.
- **An imprecise rate is not rounded:** Input `1,234 %` is rejected with a reason and a link to the rate field; it is not saved as 1.23 % or as 1.24 %.
- **Password is confirmed twice identically:** When creating an account, entering the same password twice passes; differing confirmations are rejected and neither the account nor its password is saved.

- **Available vs. required template:** Withdrawal of 1 500 Kč from an envelope with a balance of 1 000 Kč → "Cannot perform withdrawal of 1 500 Kč: available balance 1 000 Kč, requested 1 500 Kč. Nothing was saved. Reduce the amount or select another envelope." (cs: "Nelze provést výběr 1 500 Kč: dostupný zůstatek 1 000 Kč, požadováno 1 500 Kč. Nic se neuložilo. Snižte částku nebo vyberte jinou obálku.") (sec. 5/8, FR5.1).

## 6. Parent accounts, sessions, write mode and a forgotten password

This section is normative for parent accounts, sign-in, session lifetime, write mode and child view, protection against attempts, behavior for a forgotten password and the scope of child reading. Password and its validation are set by section 5; non-portability of credentials SPR-011, account preparation during restore SPR-001 point 7. Biometrics/passkeys remain outside the MVP according to FR1.5.

1. A parent account has a case-insensitively unique sign-in name, a displayable name and a password of at least 10 characters according to section 5. All parent accounts have the same rights over the single family bank; roles are not distinguished in the MVP. An account is created with double password entry, which must match; a mismatch is rejected without creating the account or any domain change. A parent who creates another account in write mode also enters their own existing password, because the account outlasts the session; a wrong one creates nothing and counts as a failed attempt according to point 6. The settings list all parent accounts by displayable and sign-in name. Changing the password requires verification with the existing password in the same write mode; it is performed by atomic replacement of the account hash, without a reference, cycle or ledger entry. The change itself does not alter domain data, calendar, cycles or history.
2. The password is stored exclusively as an Argon2id hash with a random salt according to NFR2.3 (Django Argon2 hasher); no plaintext or other reversible form is stored. The server `SECRET_KEY` and data for deriving sessions are not part of the bank backup or operational domain state.
3. A signed-in session uses a server-side Django session (DB-backed) with a cookie `HttpOnly` and `SameSite=Lax`; the `Secure` attribute is set exactly when the application is operated via HTTPS (in the MVP on LAN/VPN typically HTTP according to NFR1.2, therefore `Secure` is not required). The cookie is rotated on sign-in. A session expires after 30 days of inactivity (sliding: each request renews it) and in any case 90 days after sign-in (absolute maximum, not renewed); explicit sign-out terminates the session immediately. The session itself does not authorize writing after expiry of write mode according to point 4.
4. Write mode (`write mode`) is a time-limited part of a session: successful password verification (sign-in or re-verification) sets the moment `passwordAuthenticatedAt` in the session; a successfully saved parent write sets the moment `lastParentWriteAt`. Parent writes are permissible only within 15 minutes of the later of these two moments and at most 60 minutes after `passwordAuthenticatedAt`. Reading, browsing and refused or unfinished forms do not extend the period. After this period expires or the session is manually locked, it transitions to child view according to point 5, without the sign-in ceasing. File export, replacement by import and deletion of the entire bank require fresh password verification at most 5 minutes ago regardless of the normal write-mode period. Automatic posting by tick requires no verification.
5. Child view is available only in a valid signed-in session after locking write mode; an anonymous browser sees only the sign-in page and, while no parent account exists, the setup page (point 10). Child view allows, without further verification, only reading: overviews, history, archives for reading and simulators, for all profiles and envelopes including archived ones, without selection or filtering of a child (child sign-in does not exist). Closing the summary banner (section 7 point 3) and choosing the language (LOC-003) are allowed too. Any parent write according to FR1.3 requires write mode; an attempt to write from child view offers password re-verification and only a confirmed current summary may perform the write according to DAT-011/OPR-029. Automatic posting and tick do not need a session; time and consistency blockages apply to them the same.
6. Sign-in protection is a persistent counter of failed attempts per account (normalized sign-in name) stored in a local operational table of the server database outside the portable bank and outside the ledger (like DAT-017 point 5). After five consecutive failed attempts, further sign-in to this account is refused for 15 minutes; repeated locking after another block of five failures lasts 60 minutes. Successful sign-in resets the counter to zero. During locking, the password is not checked. The counter survives a server restart and is reset only by successful sign-in or operator reset of the account according to point 8. Protection does not bypass other blockages and must not be used as a reason for automatic deletion of history.
7. The limitation of the protection is acknowledged: it prevents guessing the password via the web interface, not an attack on the LAN/VPN, theft of an active session or a copy of the database including hashes outside the server. Especially in HTTP mode on LAN/VPN, trust in the network is part of the model (part I, NFR1.2); moving to HTTPS is a condition for expanding exposure or introducing passkeys. Backup outside the server is unencrypted according to SPR-007.
8. A forgotten password has no recovery in the application: no backdoor, no reset by email or cloud, no derivation of the password from the backup. The only recovery is operator recovery: a person with access to the server (Pi/container) sets a new account password via local Django CLI using the procedure documented in the operating manual; this does not change domain data. In the same way the operator can remove a parent account, which ends its sessions immediately and does not change domain data; the only account cannot be removed, because the setup page (point 10) would open again. Without operator access to the server, the bank remains unavailable for sign-in and the application does not offer deletion of the bank or a new account as a way around a forgotten password in the same installation. Password recovery by the operator must not be confused with backup import.
9. In the MVP a child has no write action or request queue: no "request a withdrawal/deposit" (cs: "požádat o výběr/vklad") button, no draft request waiting for the parent. A request takes place orally outside the application; all financial and non-financial writes are created only by the parent in write mode according to point 4. A simulator with arbitrary inputs according to TIM-025 and section 5 is only a preview and never creates a ledger entry, a request or a reservation.
10. While the installation has no parent account, the application offers a setup page that creates the first one with double password entry under point 1 and signs it in; the sign-in page leads to it. If the operator has set a setup code in the server environment (`MFB_SETUP_CODE`), the page creates the account only with this code; without a set code no code is asked for. The first account is created atomically only if none exists; afterwards the page is unavailable. It shows no bank data and does not activate the bank (SPR-030). It is not a way around a forgotten password (point 8). Limitation: without a setup code, anyone who can reach the server on the network before the parent can create the first account.

Approved examples for section 6:

- **Locking to child view after inactivity:** The parent signs in, enters a deposit and continues in write mode; after 15 minutes without a saved change, or 60 minutes after the last password verification, another deposit first offers password re-verification. Browsing does not count as a change. Child view meanwhile continues to show overviews, history and simulators, but no writing.
- **Anonymous browser sees only sign-in:** A new browser on the home LAN opens the server address. Without sign-in it sees no balances, children or history; only the parent account sign-in form and, while no parent account exists, the setup page (point 10).
- **Confirmation mismatch when creating an account:** When creating an account, the two entered passwords differ. The account is not created and no account or domain data is saved.
- **New account is confirmed with the own password:** The page for another parent is filled in in write mode, but without the existing password of the signed-in parent. No account is created.
- **Operator removes a parent account:** The settings list an account nobody recognizes. The operator removes it via Django CLI; its browsers are signed out and the bank is unchanged. Removing the last remaining account is refused.
- **Locking after failed sign-ins survives a restart:** After five failed attempts, the account is locked for further sign-in for 15 minutes. Restarting the container does not cancel the locking or the counter; successful sign-in after the period expires resets the counter.
- **Forgotten password is recovered by the operator:** The parent forgets the password of the sole account. The parent browser without access to the server does not sign in and the application does not offer email reset. The operator on the Pi sets a new password for the account via Django CLI; domain data are not changed by this and the parent signs in with the new password.
- **Copied DB without server secrets:** An attacker copies the operational DB outside the Pi. Passwords are protected only by Argon2id hashes of their accounts (without an additional server pepper secret); the strength of protection depends on the chosen passwords. The copy does not contain sessions or the server's `SECRET_KEY` as usable credentials for the live server.
- **Sibling sees everything for reading in child view:** A signed-in session after locking write mode shows two children overviews, histories and archived envelopes without child selection. It rejects parent writing or export without write mode/fresh verification.
- **No queue of child requests:** In child view the child finds no button for a withdrawal request; the withdrawal is entered only by the parent after an oral request in write mode. A goal simulation is thereby not saved as a request or reservation.
- **First account with and without a setup code:** In a new installation without a setup code the parent opens the server address, enters a name and a password twice and is signed in. With a setup code set, the same form is refused without the correct code and no account is created. After the first account exists, the page is unavailable in both cases.

## 7. Presentation, blocking banners and the summary banner (approved 5a–5b — banners, performance, accessibility; push notifications outside the MVP)

This section is normative for the minimal structure of screens, the content of blocking banners, the mandatory content of confirmation summaries, the summary banner without push notifications, the performance promise, the accessibility minimum and empty states. It does not replace pixel design, gamification or a promise of exact delivery. Write mode and child view are set by section 6; exact texts of inputs by section 5; scheduling by server tick TIM-021; schedule change summaries TIM-009; unverified-data mode DAT-014; export availability during blocking SPR-014; startup check DAT-012.

1. The minimal structure is list of children → list of a child's envelopes → envelope detail. The list of children shows the child's name and total balance. An envelope row in the list shows the current name, current balance, goal with a progress bar if a goal is set, and the effective rate plus bonus status (active matching yes/no). Envelope detail adds a text saying whether the rate is individual or inherited from the bank, a label with the option to edit, lifetime envelope metrics including the row "Unclassified corrections (total)" (cs: "Nezařazené korekce (součet)") (FR7.4; the DAT-003/7 identity is a test invariant and is not shown), the sentence "Of which interest: X Kč" (cs: "Z toho úroky: X Kč") derived from the interest metric (MVP, without recalculating history), a simple balance-over-time chart from ledger history (MVP, points after operations, with a text alternative, not by color alone, without photos of the child), the history of movements of the given envelope with historical names and a simulator according to TIM-025. History has a movement-type filter and full-text search of notes (normalization according to section 5); the child summary adds an envelope filter (MVP, filtering within the page, without changing domain state/schema). The progress bar is always supplemented by the visible goal and percentage, and its screen reader label contains the text value `balance / goal` (cs: `zůstatek / cíl`) and the percentage; the current balance is visible above the bar and is not repeated under it. Color alone is not a carrier of information. Archived envelopes and profiles are shown for reading in the Archive section at the end of the list; they cannot be selected for a deposit, withdrawal, transfer or correction according to OPR-024 to OPR-027.
2. No separate blocking screens. In case of a numeric limit, an unfinished check or an inconsistency, the same screen remains and a permanent banner above it. The banner contains the reason, what remains allowed for reading and export, and exactly one remedial action. It does not promise an exact resolution time or delivery. The content of the banner is normative, exact texts are not:

| Situation | Reason and allowed | Action |
| --- | --- | --- |
| Clock behind the last entry (TIM-010/3) | server clock is earlier than the latest recorded entry; new interest waits, everything else works | "Check the clock" (cs: "Zkontrolovat čas") — informational, no blocking |
| Numeric limit (TIM-023) | interest was limited to a DAT-015 limit; informational, nothing is blocked | "Show rates" (cs: "Zobrazit sazby") |
| Unfinished check (DAT-012) | data not yet verified; writes blocked until completion, indicator "Checking data" (cs: "Kontroluji data") | "Wait for completion" (cs: "Vyčkat na dokončení") |
| Inconsistency (DAT-014) | inconsistent ledger, read-only with the designation "Unverified data" (cs: "Neověřená data"); no export; restore from a backup or snapshot | "Restore from backup" (cs: "Obnovit ze zálohy") |
3. Push notifications are not in the MVP. A server tick does not create messages to the browser; on the next display of the application it may show at most one summary banner from just-completed posting (for example credited interest X Kč for Y cycles) (without blocking operations). When catching up multiple weeks, no message arises for each week separately. The banner is only an aid; without a guarantee of display time and without an open browser, nothing is delivered. The banner stays on the pages until someone closes it; closing it changes no bank data and is allowed in child view. Opening a page never closes it. "Shown once" is tracked by a local display marker (the `cycleId` of the last closed banner) in a local operational table of the server database, outside the ledger and outside the backup (like DAT-017 point 5); it carries no financial meaning and its loss only repeats or skips a banner. An import sets the marker to the latest completed cycle of the imported bank, so that only interest settled after the import is announced.

4. The application works in full even without a displayed banner; the state is always visible after opening and in history. No browser permission is required and its absence does not block writes. There is no choice of sound, vibrations or notifications per individual envelope in the MVP.

5. The limitation is acknowledged: a child will not see a weekly animation for each missed week separately, only the total; if the Pi/container is off or the browser is closed, the banner will be shown only on the next opening. This is a limitation of server operation according to TIM-021, not a violation of FR8.9.

6. The 100 ms promise from NFR3.2 applies only to one weekly interest calculation and one simulator step. The startup check, export and import run outside processing of a specific request with the indicator "Checking data" (cs: "Kontroluji data") according to DAT-012; during the check the server does not write and requests do not receive verified data. With large history, opening may show progress for seconds; this is not a breach of the promise.
7. Accessibility minimum without an audit: respect browser font enlargement, sufficient text contrast, touch targets of at least 48 CSS px, text labels for a screen reader for balances, metrics and progress bars, no information by color alone. Without special modes and without a certified audit in the MVP.
8. Empty and error states: an activated bank with zero children is a valid state and shows a prompt to create the first child, not an error. An envelope without a goal shows the balance without a progress bar, not an error. Empty history shows a state without movements, not zero as a datum. An error message has the structure according to section 5 point 7 (reason + what remains + link to the action); nothing is silently saved or trimmed.
9. Mandatory content of confirmation summaries (DAT-011, OPR-029; exact texts are not standardized): a deposit with splitting shows the total amount, final allocations per envelope after merging (OPR-004), the amount of the automatic remainder to the default envelope with explicit designation (OPR-001), old → new balance of each affected envelope (MVP) and matching impact after allocations (OPR-010, OPR-017) with status `applied / capped / reason for non-crediting` (these three are internal status values; the UI shows them as texts in its language per LOC-004/LOC-005, never as raw tokens) (MVP, only text from the stored matching reason, without a new calculation). The withdrawal summary shows the envelope's old → new balance (MVP). A rate/schedule change shows old day/time/zone/rate → new, the first next scheduled date, a warning outside 0.1–5 % and, for an increase, ≤7 days before the date (TIM-022/8, FR4.4), a notice that the full rate applies even for a shorter period and a possible long pause (TIM-009, TIM-010 point 2). Changing any confirmed datum requires a new summary and a new confirmation with a new ID; waiting does not hold a database transaction.
10. (Moved to `future-extensions.md`; the number is not reused.)
11. (Moved to `future-extensions.md`; the number is not reused.)

12. (Moved to `future-extensions.md`; the number is not reused.)

Approved examples for section 7:

- **One message for catching up:** The server (Pi/container) was off for three weeks, after starting three cycles are posted. On the next opening of the application, at most one summary banner is shown with total interest and number of cycles; details are in history.
- **Banner instead of a blocking screen:** While a limit-capped cycle is reported, the envelope list stays fully usable; the "Numerical limit" (cs: "Numerický limit") banner is informational.
- **Full operation without a banner:** The browser is closed or the banner was not displayed. Interest continues to be posted by tick, the state is visible after opening and export remains available; the application requires no browser permission.
- **Slow check does not freeze:** Large history triggers the "Checking data" (cs: "Kontroluji data") indicator at startup, the UI remains responsive and writes are blocked until completion according to DAT-012. A one-time interest calculation for preview remains immediate.
- **Empty activated bank:** After activation without children, the list shows the "Create the first child" (cs: "Založte první dítě") prompt, not an error or empty ledger; the first child arises according to SPR-029.
- **Summary shows the normalized value:** Input `1 000,50` Kč is displayed in the deposit summary as 1 000,50 Kč with splitting per envelope; only the confirmed value goes to domain validation. If impacts change versus the summary, nothing is saved and a new summary is requested (DAT-011).
- **Schedule change old → new date:** The summary shows `Sun 18:00 Europe/Prague → Wed 18:00 Europe/Prague`, the first next scheduled date and a notice that the full rate applies even for a shorter period; it will explicitly state a possible long pause in interest accrual (TIM-009, TIM-010 point 2).
- **Rate warning in the summary:** The summary of a rate change from 1 % → 10 % shows a warning outside 0.1–5 %, the first next scheduled date and the full rate even for a shorter period; confirmation is valid without a cooldown (TIM-022/8).
- **Of-which-interest sentence + chart (MVP):** Envelope has deposits 1 000 Kč and interest 30 Kč. Detail shows "Balance 1 030 Kč. Of which interest: 30 Kč." (cs: "Zůstatek 1 030 Kč. Z toho úroky: 30 Kč.") and a line chart of points after operations with the text alternative "Chart: growth from 1 000 to 1 030 Kč." (cs: "Graf: růst z 1 000 na 1 030 Kč.") (sec. 7/1, FR7.4).
- **History with filter and full text (MVP):** History of envelope "Lego" has 50 movements. Filter "interest" shows only `INTEREST`; search for "bike" in notes finds "saving for a bike" regardless of case (normalization according to section 5). Empty result shows "There is nothing in this filter — clear the filter." (cs: "V této filtraci nic není — smaž filtr."), not 0 Kč.
- **Old→new summary + matching status (MVP):** Deposit of 1 000 Kč (Lego 300, Bike 200, Savings 500 incl. remainder) shows "Savings 1 000→1 500 Kč; Lego matching: applied 200 Kč (minimum met)" (cs: "Spoření 1 000→1 500 Kč; Lego matching: applied 200 Kč (minimum splněno)"). With a budget of only 120 Kč it shows "capped 120 Kč (budget exhausted, remainder 0 Kč)" (cs: "capped 120 Kč (rozpočet vyčerpán, zbytek 0 Kč)").

## Specification status and remaining dependencies

This consolidated web specification replaces the original two-document Android specification for the purposes of implementing the web version. No product choices blocking the MVP's common flows remain open (the terminology ambiguities listed in `revision-status.md` §6 do not change any rule and are resolved separately); the remaining items are implementation/operational decisions outside the normative contract:

1. The concrete repository/GHCR namespace name, image naming strategy and access token for the Pi will be determined when the repository is deployed (decision: GitHub Actions multi-arch build, ARM64+AMD64, SHA/semver tags, pinned digest on the Pi). The specification only requires that the image contain no secrets and that, after transitioning from a local build, the Pi download the image from GHCR.
2. The operating deployment manual (Compose project, env file on the Pi outside the repository, optional setup code for the first parent account, password reset via Django CLI, recommended host backup of the SQLite volume outside the Pi according to SPR-011 point 6) is part of the implementation delivery, not the domain specification.
3. Exact visual design, CSS/HTMX components and exact texts of banners are not standardized; structural content is determined by sections 5 and 7 and the respective DAT/TIM/OPR/SPR/SCH requirements.

## 8. Language and Localization (LOC)

1. **LOC-001 (Specification language):** The normative language of this
   specification is English (en_US). It is the single normative source of
   the rules in this document; no parallel Czech specification is kept.
   Where UI wording is quoted here, the English wording is the source
   string, which the English UI shows, and the Czech wording beside it is
   its official Czech translation. See ADR 0001.
2. **LOC-002 (Product name):** The product's name in English is
   **My First Bank**; its official Czech name is *Dětská Rodičovská Banka*.
   English texts and the English UI use the English name; the Czech UI
   uses the Czech name.
   The former `drb` project identifiers are renamed to `mfb` (repository,
   schema file and `$id`, the `mfb-backup` format value; the former diagnostic format no longer exists);
   the backup format structure and `formatVersion` did not change.
3. **LOC-003 (UI language):** The UI languages are Czech (`cs`) and
   English (`en`). The language belongs to the device (its browser), not
   to the bank or to a parent account:
   - On a device where nobody has chosen, the UI follows the browser's
     `Accept-Language`. If that asks for neither language, the UI is in
     English.
   - A choice made by hand wins over the browser. It is remembered on that
     device, also after signing out, and changes no other device.
   - Choosing the language is not a write to the bank. It is allowed
     without signing in and in child view, and it neither needs nor extends
     write mode (section 6 point 4).
   - The language affects only how the UI displays and reads values (LOC-006,
     section 5 point 2) and the initial name of a new child's first
     envelope (OPR-022). Changing it changes no stored value, no zone
     (TIM-001) and no other domain default or rule. It is not in a backup.
   - URLs do not contain the language.

   See ADR 0007.
4. **LOC-004 (Source strings):** Every user-visible string is written in
   code as an English source string (msgid) through Django gettext
   (`gettext`/`gettext_lazy`, including templates). No user-visible text
   may bypass the message catalogs, and no catalog may be replaced by a
   custom string dictionary.
5. **LOC-005 (Czech catalog completeness):** Every user-visible string
   ships with a complete Czech translation in
   `locale/cs/LC_MESSAGES/django.po`; `.po` files are versioned and `.mo`
   files are generated at build time, never committed. A missing or empty
   Czech translation falls back to the English source string during
   development only; releasing with an untranslated string is a defect
   and is blocked by an automated check (the complete-catalog gate).
   English is the source text (LOC-004) and has no catalog.
6. **LOC-006 (Display formatting):** Numbers, money and dates are formatted
   by the UI language. The currency is the Czech crown, designated `Kč`
   after the amount, in both languages.
   - The Czech UI uses the `cs_CZ` locale (decimal comma, space as the
     thousands separator).
   - The English UI uses a decimal point, a comma as the thousands
     separator, no space before the percent sign, the day before the month
     and a 24-hour clock: `1,234.50 Kč`, `1.25%`,
     `27 December 2026, 21:26`.

   This rule governs display only; number input is set by section 5
   point 2. Amounts and rates in the texts and examples of this
   specification are written in the Czech format unless stated otherwise;
   that does not prescribe the format of the English UI.
7. **LOC-007 (Terminology):** Canonical domain and UI terms in English
   with their official Czech equivalents are defined in the repository
   root `GLOSSARY.md`. A Czech translation in a catalog or quoted in this
   specification must use the glossary's Czech equivalent; the glossary
   governs wording, this specification governs domain rules.
8. **LOC-008 (User-entered data):** Free user-entered text (profile and
   envelope names, notes) is stored and exported verbatim in whatever
   language the user entered; examples in this specification and in the
   schema fixtures are illustrative values only and imply no storage,
   validation or export language rule.
