## Executive Summary: The Global IT Outage

## Executive Summary: The Global IT Outage

On 19 July 2024, the American cybersecurity company CrowdStrike distributed a faulty update to its Falcon Sensor security software that caused widespread problems with Microsoft Windows computers running the software. As a result, roughly 8.5 million systems crashed and were unable to properly restart, in what has been called the largest outage in the history of information technology and "historic in scale."

On 19 July 2024 at 04:09 UTC, CrowdStrike distributed a faulty configuration update for its Falcon sensor software running on Windows PCs and servers. A modification to a configuration file responsible for screening named pipes, Channel File 291, caused an out-of-bounds memory read in the Windows sensor client that resulted in an invalid page fault, causing machines to either enter into a bootloop or boot into recovery mode.

The outage disrupted daily life, businesses, and governments around the world. Many industries were affected — airlines, airports, banks, hotels, hospitals, manufacturing, stock markets, broadcasting, gas stations, retail stores, and governmental services, such as emergency services and websites. The worldwide financial damage has been estimated to be tens of billions. The CrowdStrike Windows outage highlighted the vulnerabilities of modern society's heavy reliance on technology.

Critically, this was not a cyberattack from foreign threat actors — the incident was caused by a CrowdStrike rapid response content update. CrowdStrike confirmed it was actively working with customers impacted by a defect found in a single content update for Windows hosts, noting that Mac and Linux hosts were not impacted, that the issue was not a security incident or cyberattack, and that the issue had been identified, isolated, and a fix had been deployed.

Within hours, the error was discovered and a fix was released, but because many affected computers had to be fixed manually, outages continued to linger on many services. CrowdStrike began working with customers and partners to bring systems online as quickly as possible, initially through manual remediation, enabling systems to come back online within hours following the initial incident. As of July 29, approximately 99% of Windows sensors were back online.

In a live interview on NBC's *Today*, CrowdStrike CEO George Kurtz apologised to the public, saying company leaders were "deeply sorry for the impact that we've caused to customers, to travellers, to anyone affected by this, including our companies." On behalf of everyone at CrowdStrike, Meyers also expressed a formal apology before Congress, stating: "We are deeply sorry this happened and are determined to prevent it from happening again."

In a striking coda to the incident, CrowdStrike won the 2024 Pwnie Awards for the *Most Epic Fail*, which CrowdStrike president Michael Sentonas accepted in person at DEF CON's annual Pwnie Awards show.

## Technical Root Cause and Flawed Content Deployment

# Technical Root Cause and Flawed Content Deployment

## Overview of the Falcon Sensor Architecture

CrowdStrike delivers security content configuration updates to its sensors in two ways: Sensor Content shipped directly with the sensor, and Rapid Response Content designed to respond to the changing threat landscape at operational speed. CrowdStrike delivers security content configuration updates to sensors in two ways: Sensor Content that is shipped with the sensor directly, and Rapid Response Content that is designed to respond to the changing threat landscape at operational speed. The processing of this content relies on several interacting components. The processing of regex-based Rapid Response Content on the sensor involves a Content Interpreter — part of the sensor C++ code which can test input strings against regexes — and Template Types, which contain predefined fields for threat detection engineers to leverage in Rapid Response Content. Template Types are expressed in code and compiled into the sensor at build time.

A critical supporting artifact is the Template Type Definitions file. The Template Type Definitions file defines the parameters of each Template Type, including information about which Channel File will deliver the Rapid Response Content for each Template Type, how many inputs the Template Type is meant to use, and what kind of data is required for each input. Validating content against this file is the responsibility of the Content Validator. The Content Validator checks the validity of channel files against their definition in the Template Type Definitions file.

## Channel File 291 and the IPC Template Type

Channel File 291 is an update that was designed to improve how Falcon evaluates named pipe execution on Microsoft Windows. Named pipes are a common type of communication mechanism for interprocess communications on Microsoft Windows. IPC Template Instances are delivered as Rapid Response Content to sensors via a corresponding Channel File numbered 291.

On March 5, 2024, following a successful stress test, the first Rapid Response Content for Channel File 291 was released to production as part of a content configuration update, with three additional Rapid Response updates deployed between April 8, 2024 and April 24, 2024. These Template Instances performed as expected in production.

## The Core Input Parameter Mismatch

At the heart of the incident lay a subtle but catastrophic mismatch between the number of input fields defined and the number actually supplied at runtime. The new IPC Template Type defined 21 input parameter fields, but the integration code that invoked the Content Interpreter with Channel File 291's Template Instances supplied only 20 input values to match against. At the time of the incident, the sensor code for the IPC Template Type described 20 different input sources for use by the Template Instance, meaning that when the sensor wanted to make a detection decision based on the IPC Template Type, it would supply 20 different input sources to the Content Interpreter. However, the definition of the IPC Template Type in the Template Type Definitions file stated that it expected 21 input fields, resulting in Template Instances in Channel File 291 that expected to operate on 21 inputs.

This mismatch went undetected for months. This parameter count mismatch evaded multiple layers of build validation and testing, as it was not discovered during the sensor release testing process, the Template Type stress testing, or the first several successful deployments of IPC Template Instances in the field. In part, this was due to the use of wildcard matching criteria for the 21st input during testing and in the initial IPC Template Instances. During the development and testing phases, the scenarios tested did not include cases where the final input parameter contained a new configuration that needed a corresponding rule.

## The July 19, 2024 Deployment and How the Flaw Was Triggered

On July 19, 2024, two additional IPC Template Instances were deployed. One of these introduced a non-wildcard matching criterion for the 21st input parameter. These new Template Instances resulted in a new version of Channel File 291 that would now require the sensor to inspect the 21st input parameter. One of the configurations sent on July 19, 2024, contained an extra input for which there was no defined action. This mismatch led the software to follow a configuration without knowing which rules to follow, triggering a malfunction.

The Content Validator, which should have caught this inconsistency, failed to do so. The Content Validator evaluated the new Template Instances; however, it based its assessment on the expectation that the IPC Template Type would be provided with 21 inputs. This resulted in the problematic Template Instance being sent to the Content Interpreter. Due to a bug in the Content Validator, one of the two Template Instances passed validation despite containing problematic content data.

## Out-of-Bounds Memory Read and System Crash

Once the faulty content reached the sensor, the consequences were immediate and severe. Sensors that received the new version of Channel File 291 carrying the problematic content were exposed to a latent out-of-bounds read issue in the Content Interpreter. At the next IPC notification from the operating system, the new IPC Template Instances were evaluated, specifying a comparison against the 21st input value. The Content Interpreter expected only 20 values. Therefore, the attempt to access the 21st value produced an out-of-bounds memory read beyond the end of the input data array.

In summary, it was the confluence of these issues that resulted in a system crash: the mismatch between the 21 inputs validated by the Content Validator versus the 20 provided to the Content Interpreter, the latent out-of-bounds read issue in the Content Interpreter, and the lack of a specific test for non-wildcard matching criteria in the 21st field.

CrowdStrike describes the root cause as a memory safety issue — specifically a read out-of-bounds access violation in the CSagent driver. When received by the sensor and loaded into the Content Interpreter, problematic content in Channel File 291 resulted in an out-of-bounds memory read triggering an exception. This unexpected exception could not be gracefully handled, resulting in a Windows operating system crash (BSOD).

## Scope and Inability to Defer Updates

The impact of the faulty update was broad and difficult to contain. The problem affected systems running Windows 10 and Windows 11 running the CrowdStrike Falcon software, though most personal Windows PCs were unaffected, since CrowdStrike's software was primarily used by organisations. Computers running macOS and Linux were unaffected, as the problematic content file was only for Windows. Compounding the problem, the CrowdStrike software did not provide a way for subscribers to delay the installation of its content files. CrowdStrike reverted the content update at 05:27 UTC, and devices that booted after the revert were not affected. However, by that time, CrowdStrike had noticed its error and reverted the change, but for many of its users that reversion came too late as they had already updated, leading to BSOD and inoperable systems.

## Global Disruptions Across Key Sectors

## Global Disruptions Across Key Sectors

The CrowdStrike outage of July 19, 2024, triggered by a faulty software update, cascaded across virtually every critical sector of the global economy, affecting millions of people across dozens of countries.

### Aviation

The impact on aviation was immediate and severe. The outage grounded thousands of flights worldwide, leading to significant delays and cancellations of more than 10,000 flights around the world. In the United States, affected airlines included Delta, United, and American Airlines, which were forced to cancel hundreds of flights until systems were restored.

Delta, United, and American Airlines flights were grounded due to a communication issue, according to the FAA. Delta's difficulties proved particularly long-lasting. Delta experienced an operational meltdown, resulting in thousands of flight cancellations. Thousands of travelers were stuck at Atlanta airport overnight, with the travel mess expected to last days. Delta eventually came under federal investigation as it cancelled thousands of flights. Families were left scrambling after Delta barred unaccompanied minors from flying alone in the wake of the outage.

Southwest Airlines, the third largest US major airline by domestic passengers, was entirely unaffected. A Southwest spokesperson confirmed that the airline had seen no impact from the CrowdStrike outage but refused to confirm speculation among aviation industry analysts that it had been shielded by its notoriously outdated software.

The flight delays meant that many people who had travelled to the 2024 Republican National Convention—which concluded the day the outages started—were stuck in the convention's host city of Milwaukee, Wisconsin.

Montréal–Trudeau International Airport and Toronto Pearson International Airport were affected in Canada, and Porter Airlines cancelled all flights.

Qantas and Jetstar cancelled multiple flights at Tasmanian airports due to the global IT outage. Jetstar Japan also cancelled some domestic flights due to the system failure.

The global Microsoft outage hit Hong Kong airport, forcing manual check-in. HK Express cancelled 24 flights originally scheduled for July 20.

All Spanish airports were impacted by the IT outage, according to the operator. Heathrow Airport was also hit by the outage, with a baggage handler confirming the disruption.

There were also problems at Brussels Airport and with SNCB, Belgium's national railway operator. Prague Airport was affected by an outage of its global check-in system.

Flights were delayed at Dublin Airport and Knock, with NCT centres shut and the TFI app going down in Ireland.

### Healthcare

Hospitals and healthcare clinics around the world faced significant disruptions in appointment systems, leading to delays and cancellations. US hospitals cancelled non-urgent surgeries as airports faced major delays.

The London Ambulance Service received 4,500 emergency calls amid the global IT outage and 31°C heat. GP surgeries on the Isle of Man were also affected by the worldwide IT outage.

In Belgium, two hospitals were among those affected, alongside government services, banks, postal services, and airports. Amadora-Sintra Hospital in Portugal also experienced problems due to the Microsoft failure.

The CrowdStrike outage shut down hospital operations, as reported by Newsweek. NPR reported that the CrowdStrike outage disrupted many industries, with hospitals being especially vulnerable.

Both LabCorp and Quest Diagnostics were reported as affected by the technical outage.

### Emergency Services

Some states also reported 911 emergency services being affected, including Alaska, Indiana, and New Hampshire. Alaska experienced a widespread 911 outage. 911 and other Phoenix area emergency systems were also affected by the software outage. Middletown police issued an "urgent" alert confirming the outage was impacting phones and 911 service.

In Copenhagen, an IT breakdown blocked automatic fire alarms from reaching the fire department.

### Financial Services

Online banking systems and financial institutions around the world were affected by the outage, with multiple payment platforms directly impacted and some individuals not receiving expected paychecks.

Banks that were affected included Chase, Bank of America, Wells Fargo, U.S. Bank, Capital One, and Charles Schwab in the US; RBC, Scotiabank, and TD Bank in Canada; Capitec Bank and other South African banks; several Israeli banks; and several banks in the Philippines, including RCBC, Metrobank, LandBank, BDO, UnionBank, BPI, and PNB. Microsoft and CrowdStrike stocks also fell as a result of the outage, with CrowdStrike's stock falling more than 11% on July 19, while Microsoft stock was down less than 1%.

### Transportation

Public transit in multiple cities was affected, including Chicago, Cincinnati, Minneapolis, New York City, and Washington, D.C.

Canadian flights, hospitals, and border services were also disrupted during the global technology outage.

Irish airlines, public transport, and NCT services were hit as Microsoft scrambled to fix the global IT outage.

### Media and Broadcasting

Multiple media and broadcast outlets around the world, including British broadcaster Sky News, were taken off the air by the outage. Planes were grounded, trains disrupted, and Sky News was taken off air due to the Microsoft tech issue.

### Olympics and Sporting Events

The cyber outage impacted Paris Olympics accreditation and uniform deliveries, affecting preparations for the 2024 Summer Olympics. Global IT problems also affected the Swedish Allsvenskan football league.

### Retail and Commerce

The Microsoft outage shut down Starbucks' mobile ordering app. Amazon warehouses and internal software were also disrupted by the outage. Speedway stations were among the businesses affected by the internet outage.

## Remediation and System Recovery

## Remediation and System Recovery

When the outage struck on July 19, 2024, CrowdStrike's CEO moved quickly to address the situation. CrowdStrike confirmed it was actively working with impacted customers, noting that the defect affected only Windows hosts, that Mac and Linux hosts were not impacted, and that the issue had been identified, isolated, and a fix deployed. By 09:45 UTC, the CEO confirmed that the fix was deployed and that the problem was not the result of a cyberattack.

### Immediate Recovery Steps

For affected machines, the initial remediation path was relatively straightforward in some cases. Affected machines could be restored by rebooting while connected to the network, ideally while connected to Ethernet, thus providing the opportunity to download the reverted channel file, with multiple reboots reportedly required. In more persistent cases, however, the process was considerably more involved. If crashes persisted, remediation required booting into safe mode or the Windows Recovery Environment and deleting any `.sys` file beginning with `C-00000291-` with a timestamp of 04:09 UTC in the `%windir%\System32\drivers\CrowdStrike\` directory.

On July 21, 2024, Microsoft released a recovery tool that uses a USB drive to boot and repair affected systems. Microsoft also published a blog post providing links to various remediation solutions and outlining their actions in response to the outage, which included working with CrowdStrike to expedite restoring services to disrupted systems.

### The Challenge of Scale and Manual Intervention

The recovery process proved to be a significant operational challenge for many organizations. While CrowdStrike quickly identified and deployed a fix, the recovery process for businesses was complex and time-consuming, as the problematic update caused the underlying Windows OS to trigger a Blue Screen of Death (BSOD), rendering systems inoperative using the normal boot process. IT administrators had to manually boot affected systems into Safe Mode or the Windows Recovery Environment to delete the problematic channel file 291 and restore normal operations — a labor-intensive process, especially for organizations with many affected devices, and in some cases requiring physical access to each machine.

Because this process needed to be done locally on each individual machine, it was "expected to take days" for affected businesses to restore all systems, with technical staff needing to reboot affected computers individually with manual intervention on each system.

### BitLocker Complications

The recovery effort was further complicated for organizations using disk encryption. On devices with Windows' BitLocker disk encryption enabled — which corporations often use to increase security — the problem was exacerbated because the 48-digit numeric BitLocker recovery keys, unique to each system, required manual input, with additional challenges supplying the recovery keys to end users working remotely. Additionally, several organisations utilising local servers for BitLocker recovery key storage could not access keys that were stored on servers that themselves had crashed. The use of Microsoft Windows BitLocker encryption technology by some organizations made recovery significantly more time-consuming, as BitLocker recovery keys were required.

### CrowdStrike's Ongoing Support

CrowdStrike began working with customers and partners to bring systems online as quickly as possible, initially through manual remediation, with these efforts enabling systems to come back online within hours following the initial incident. On July 22, 2024, CrowdStrike introduced automated techniques to accelerate remediation. CrowdStrike also deployed personnel and engaged with strategic partner services teams to assist customers with recovery efforts, while providing continuous and transparent updates throughout the response.

### Recovery Outcomes

While it was initially estimated that it could potentially take months for some organizations to entirely recover all affected systems, CrowdStrike reported that as of July 29, 2024, approximately 99% of affected Windows sensors were back online. CrowdStrike noted that ~99% of Windows sensors were online compared to before the content update, with a typical variance of approximately 1% week-over-week in sensor connections.

### Lessons for Future Preparedness

The incident underscored the importance of robust business continuity planning. Manual workarounds ensure critical business processes can continue even when technology fails — an approach common before the digital age that, when documented and practiced, can help mitigate the effect of outages, ensuring businesses can still operate and serve their customers. More broadly, having extensive disaster recovery and business continuity practices and plans in place is critical, including the use of redundant systems and infrastructure to minimize downtime and ensure critical functions can switch to backup systems when needed.

## Post-Incident Enhancements and Future Prevention

## Post-Incident Enhancements and Future Prevention

In the wake of the July 19, 2024 incident, CrowdStrike has undertaken a comprehensive set of measures spanning validation improvements, deployment strategy overhauls, enhanced testing, and independent third-party reviews to prevent similar incidents from occurring in the future.

### Enhanced Validation and Content Checking

CrowdStrike moved to prevent the creation of problematic Channel 291 files by implementing validation for the number of input fields, directly addressing the mismatch that triggered the outage. Additional checks in the Content Validator were also planned for release into production by August 19, 2024. Bounds checking was enhanced in the Content Interpreter for Rapid Response Content in Channel File 291, with this fix added on July 25, 2024, and general availability expected August 9, 2024—backported to all Windows sensor versions 7.11 and above through a sensor software hotfix release.

Additional runtime checks have been added to the system to ensure that data provided matches the system's expectations before any processing occurs, with further enhancements to validation and quality assurance safeguards, including more granular controls, under development.

### Improved Testing Procedures

CrowdStrike has completed updates to its Content Configuration System test procedures, including upgraded tests for Template Type development, with automated tests for all existing Template Types—which are part of the sensor and contain predefined fields for threat detection engineers to leverage in Rapid Response Content.

CrowdStrike's software code continues to be certified by Microsoft through the Windows Hardware Quality Labs (WHQL) program and tested through a quality assurance process, with configurations validated to conform with the expected input specification.

### Overhauled Deployment Strategy

CrowdStrike is implementing a staggered deployment strategy for Rapid Response Content, in which updates are gradually deployed to larger portions of the sensor base, starting with a canary deployment. Monitoring for both sensor and system performance is being improved, with feedback collected during Rapid Response Content deployment to guide a phased rollout.

Additional deployment layers and acceptance checks for the Content Configuration System have been completed, with an updated deployment ring process ensuring Template Instances pass successive deployment rings before rollout into production. Updates are now treated like code updates, with internal testing and phased implementation, and a new "system of concentric rings" approach for rolling out updates has been implemented.

### Increased Customer Control

New capabilities have been implemented and deployed to CrowdStrike's cloud that allow customers to control how Rapid Response Content is deployed, with additional functionality planned for the future. Customers can now choose their level of update adoption: early adopter, general availability, or opt-out/delay. Content update details will also be provided via release notes, which customers can subscribe to.

### Independent Third-Party Reviews

CrowdStrike has engaged two independent third-party software security vendors to conduct further review of the Falcon sensor code for both security and quality assurance, as well as an independent review of the end-to-end quality process from development through deployment—with both vendors having started reviews with an immediate focus on the July 19 impacted code and process. This work is ongoing as part of CrowdStrike's focus on security and resilience by design.

### Commitment to Transparency

Since the incident, CrowdStrike has endeavored to be transparent and committed to learning from what took place, undertaking a full review of its systems and beginning to implement plans to bolster its content update procedures so that it emerges from the experience as a stronger company. In addition to the preliminary Post Incident Review, CrowdStrike committed to publicly releasing the full Root Cause Analysis once the investigation was complete.

## Broader Implications, Liability, and Industry Lessons

## Broader Implications, Liability, and Industry Lessons

### Financial and Legal Ramifications

The CrowdStrike outage carried staggering economic consequences across the globe. Cyber risk quantification company Kovrr calculated that the total cost to the UK economy will likely fall between £1.7 and £2.3 billion ($2.18 and $2.96 billion). In the United States, specialist cloud outage insurance firm Parametrix estimated that the top 500 US companies by revenue, excluding Microsoft, had faced near $5.4 billion in financial losses because of the outage, but only between $540 million to $1.08 billion of those losses would be insured. At the broadest scale, the worldwide financial damage has been estimated to be tens of billions.

Despite these enormous losses, CrowdStrike's legal exposure may be more limited than many affected parties hoped. CrowdStrike's own terms and conditions for their Falcon software limit liability to "fees paid," effectively a refund, though larger customers may have negotiated different terms. In the EU, it is possible that CrowdStrike will be held liable under a GDPR regulation related to the impact of security incidents on user data.

### Delta Air Lines and Shareholder Litigation

One of the most prominent legal battles to emerge from the incident involved Delta Air Lines. The airline publicly stated that the CrowdStrike outage cost it $500 million, and litigation followed. Meanwhile, mandating disclosure of breaches and vulnerabilities has also been suggested; in an interview with *Wired*, cybersecurity consultant Jake Williams said that this outage has "shown why pushing updates without IT intervention is unsustainable," and that "people may now demand changes in this operating model."

### Reactions from Industry and Public Figures

The outage drew sharp reactions from prominent figures across technology and business. Elon Musk—CEO of Tesla, X Corp, Neuralink, and SpaceX—posted on X that CrowdStrike had been "deleted from all our systems." AirAsia CEO Tony Fernandes demanded answers and compensation for millions of dollars in revenue he said the company had lost in the incident.

Cybersecurity consultant Troy Hunt called the incident the "largest IT outage in history," adding: "This is basically what we were all worried about with Y2K, except it's actually happened this time." News reporters used the term "digital pandemic" to describe the outage.

### Geopolitical Dimensions

The outage also highlighted geopolitical fault lines in global technology dependence. China, which has striven toward self-sufficiency in IT, saw no impact on its daily services including airlines and banks, although some foreign branch companies and luxury hotels in the country were affected. Russia and Iran—both restricted by international sanctions from using the services of American high-tech companies—reported no disruptions.

An editorial in the Chinese state-run *Global Times* suggested a need for decreased dependency on Western firms, stating that reliance on "top companies to lead network security efforts" can introduce security risks and noting the perceived irony of the United States leading global security efforts while major companies monopolize the industry. Chinese cybersecurity companies such as 360 Security, QAX, and Tencent took advantage of the CrowdStrike incident to promote their own software.

### The Monoculture Debate and Systemic Risk

The incident reignited debate about the dangers of technological monocultures. The outage raised questions about oligopoly and centralisation in the information technology sector, as the majority of the world's computers use Microsoft Windows, creating a monoculture that reduces resiliency. Ciaran Martin, a cybersecurity expert, said, "This is a very, very uncomfortable illustration of the fragility of the world's core internet infrastructure." Critical infrastructure expert Gregory Falco added, "Cybersecurity providers are part of this homogenous backbone of modern systems and are so core to how we operate that a glitch in their operations will have similar impacts to failures in systems that are household names."

Security experts suggested more redundancy to avoid single points of failure, wider use of decentralised and heterogeneous federated systems, and public anger at the failure of political leaders to regulate for diversity and competition. Conversely, cybersecurity expert Andrew Plato argued that monocultures are a net positive: "from a security perspective, there's actually a lot of benefits to running a smaller, standardised set of software, because it allows you to spot a problem quicker and easier."

### Microsoft, the EU, and Kernel Access

Microsoft blamed a 2009 antitrust agreement with the European Union that they said forced them to sustain low-level kernel access to third-party developers. However, the document does not explicitly state that Microsoft has to provide kernel-level access and does not mention kernels at any point, but says Microsoft must provide access to the same APIs used by its own security products. The EU rejected the allegations. The European Commission spokesperson told Euronews that "Microsoft is free to decide on its business model. It is for Microsoft to adapt its security infrastructure to respond to threats in line with EU competition law. Additionally, consumers are free to benefit from competition and choose between different cybersecurity providers." The spokesperson also noted that "the incident was not limited to the European Union and that Microsoft has never raised any concerns about security with the Commission either before or after the incident."

### Exploitation by Threat Actors and Phishing Risks

While the outage was not due to a cyberattack, threat actors took advantage of the incident. Governments worldwide and cybersecurity agencies warned of digital phishing scams after the incident, as cyber criminals started sending phishing emails purporting to be CrowdStrike support and impersonating CrowdStrike staff in phone calls shortly afterward. Among the malicious activities reported were phishing emails sent to customers posing as CrowdStrike support, fake phone calls impersonating CrowdStrike staff, selling scripts claiming to automate recovery from the botched update, and posing as independent researchers claiming the outage was due to a cyberattack and offering remediation insights.

### Industry Lessons: Testing, Redundancy, and Business Continuity

Experts speculated that the update was not put through routine patch management procedures—such as testing the update in a sandbox—to verify there were no problems. While it has been a best practice for years to allow automated updates to ensure systems are always up to date, the CrowdStrike issue laid bare the underlying risk with that approach. For mission-critical systems, testing updates before deployment or having some form of staging environment before pushing updates to production might help to mitigate some risk.

The concept of "community immunity" from the public health world applies directly to cybersecurity: as more organizations join a shared security network, the collective security of all customers improves, with each customer and each endpoint contributing additional context and visibility, making the system smarter and faster in detecting and mitigating threats. However, the outage demonstrated that this same interconnectedness also concentrates systemic risk—a lesson the entire industry will be grappling with for years to come.

## Disputed Claims

- **Configurations read by the code are validated to conform with the expected input specification.**
  Rationale: While the text initially states that configurations are validated to conform with the expected input specification, it then explicitly mentions that "Our validation and testing processes in use for the past decade did not catch this unexpected discrepancy. These validation checks missed this specific scenario," directly contradicting the claim that configurations are always validated successfully.
  Sources: [^M3::p3::seg1]

- **Multiple distinct host IDs are identified across the claims.**
  Rationale: Reconciler pre-flag: input claims disagreed before merge.
  Sources: [^L1::evt_0002] [^L1::evt_0003] [^L1::evt_0005] [^L1::evt_0007] [^L1::evt_0009] [^L1::evt_0012] [^L1::evt_0013] [^L1::evt_0015] [^L1::evt_0018] [^L1::evt_0019] [^L1::evt_0021] [^L1::evt_0022] [^L1::evt_0023] [^L1::evt_0024] [^L1::evt_0027] [^L1::evt_0029] [^L1::evt_0030] [^L1::evt_0031] [^L1::evt_0033] [^L1::evt_0036] [^L1::evt_0037] [^L1::evt_0039] [^L1::evt_0040] [^L1::evt_0042] [^L1::evt_0043] [^L1::evt_0045] [^L1::evt_0046] [^L1::evt_0048] [^L1::evt_0050] [^L1::evt_0051]

- **The delivery status is subject to conflicting claims regarding whether it is rolled back or delivered.**
  Rationale: Reconciler pre-flag: input claims disagreed before merge.
  Sources: [^L1::evt_0001] [^L1::evt_0007] [^L1::evt_0019] [^L1::evt_0022] [^L1::evt_0034] [^L1::evt_0037] [^L1::evt_0046]

- **Sensor versions 7.09.0, 7.10.0, 7.11.0, and 7.11.1 are reported, with some systems running version 7.11 and above.**
  Rationale: Reconciler pre-flag: input claims disagreed before merge.
  Sources: [^L1::evt_0003] [^L1::evt_0006] [^L1::evt_0009] [^L1::evt_0012] [^L1::evt_0015] [^L1::evt_0018] [^L1::evt_0021] [^L1::evt_0024] [^L1::evt_0027] [^L1::evt_0030] [^L1::evt_0033] [^L1::evt_0036] [^L1::evt_0039] [^L1::evt_0042] [^L1::evt_0045] [^L1::evt_0048] [^L1::evt_0051] [^M1::p1::seg1] [^M1::p4::seg0] [^M7::seg0]

- **The sensor status is reported as crashed, running, and rolled back, indicating contradictory information.**
  Rationale: Reconciler pre-flag: input claims disagreed before merge.
  Sources: [^L1::evt_0003] [^L1::evt_0006] [^L1::evt_0009] [^L1::evt_0015] [^L1::evt_0018] [^L1::evt_0027] [^L1::evt_0030] [^L1::evt_0033] [^L1::evt_0051]

- **There is a dispute regarding the stop code, with claims stating it is 0xDEADDEAD and others stating it is 0x00000050.**
  Rationale: Reconciler pre-flag: input claims disagreed before merge.
  Sources: [^L1::evt_0005] [^L1::evt_0023] [^L1::evt_0029] [^L1::evt_0050]

- **Minidump paths are specified for events.**
  Rationale: Reconciler pre-flag: input claims disagreed before merge.
  Sources: [^L1::evt_0002] [^L1::evt_0041]

- **Channel File 291, dated 2024-07-19, contains problematic content that causes an out-of-bounds read due to a validation bug.**
  Rationale: Reconciler pre-flag: input claims disagreed before merge.
  Sources: [^M1::p2::seg0] [^M2::p2::seg0] [^M6::seg24] [^M7::seg4] [^M8::seg1]

- **Template Instances are created and configured via the Content Configuration System, undergo testing, and are released to production as bundles within Rapid Response Content updates.**
  Rationale: The evidence explicitly states that Template Instances are created and configured via the Content Configuration System, undergo testing (e.g., validation checks by the Content Validator, stress testing, and new test procedures), and are released to production as part of Rapid Response Content updates, which are described as bundles of Template Instances delivered via channel files. [NLI override: contradiction prob=1.00 on chunks M1::p7::seg0 vs M7::seg2]
  Sources: [^M1::p5::seg1] [^M1::p6::seg0] [^M1::p7::seg0] [^M7::seg2] [^M7::seg3]

- **Rapid Response Content protects against evolving threats, but claims conflict on whether it is released rapidly or gradually.**
  Rationale: Reconciler pre-flag: input claims disagreed before merge.
  Sources: [^M1::p7::seg0] [^M3::p3::seg1] [^M3::p5::seg0] [^M7::seg0] [^M7::seg1]

- **Conflicting claims state sensor content is either shipped with the sensor and not dynamically updated, or deployed via Channel Files by the Content Configuration System for updates.**
  Rationale: Reconciler pre-flag: input claims disagreed before merge.
  Sources: [^M1::p7::seg1] [^M7::seg0] [^M7::seg1] [^M7::seg2] [^M7::seg3]

- **The control flow reads an invalid pointer into register r8, attempts a read, performs a NULL pointer check, and then takes the first jump.**
  Rationale: The evidence states that after reading the invalid pointer, the control flow first takes a jump, then performs a NULL pointer check, and only after that attempts a read. This contradicts the claim's asserted order where the read and NULL pointer check occur before the jump.
  Sources: [^M1::p12::seg0]

- **CrowdStrike protects critical organizations from sophisticated threats by integrating intelligence, securing endpoints/cloud, and leveraging the OODA loop, while also managing GDPR and impersonation risks.**
  Rationale: While the canonical claim that CrowdStrike protects organizations by integrating intelligence, securing endpoints/cloud, and leveraging the OODA loop is supported by the provided text (M3::p1::seg0, M3::p2::seg0, M3::p6::seg0), the final part of the claim regarding managing GDPR and impersonation risks is contradicted. The text indicates that CrowdStrike faced potential liability under GDPR regulations and was reported to have breached GDPR Article 32 following an incident (M6::seg4). Furthermore, CrowdStrike had to issue a warning that malicious actors might try to impersonate its staff (M6::seg21), suggesting a challenge or failure in managing impersonation risks rather than successfully mitigating them.
  Sources: [^M3::p1::seg0] [^M3::p2::seg0] [^M3::p6::seg0] [^M6::seg21] [^M6::seg4]

- **A faulty Windows update causes machines to enter a bootloop, recovery mode, or triggers a Blue Screen of Death.**
  Rationale: The evidence indicates that a faulty update from CrowdStrike, an endpoint security vendor, was responsible for causing Windows machines to enter bootloops, recovery mode, or trigger a Blue Screen of Death. The claim states that a 'faulty Windows update' was the cause, which is contradicted by the source of the update described in the text.
  Sources: [^M6::seg1] [^M8::seg5]

- **Delta Air Lines and CrowdStrike are engaged in dueling lawsuits following a July outage and related financial losses.**
  Rationale: Reconciler pre-flag: input claims disagreed before merge.
  Sources: [^M6::seg10] [^M6::seg21] [^M6::seg54] [^M6::seg55] [^M8::seg4]

- **A global Microsoft IT outage causes widespread disruptions, though its impact on certain regions and sectors is disputed.**
  Rationale: Reconciler pre-flag: input claims disagreed before merge.
  Sources: [^M6::seg31] [^M6::seg33] [^M6::seg34] [^M6::seg35] [^M6::seg42] [^M6::seg43] [^M6::seg45] [^M6::seg51] [^M6::seg57] [^M6::seg58]

- **Configurations read by the code are validated to conform with the expected input specification.**
  Rationale: While the text initially states that configurations are validated to conform with the expected input specification, it then explicitly mentions that "Our validation and testing processes in use for the past decade did not catch this unexpected discrepancy. These validation checks missed this specific scenario," directly contradicting the claim that configurations are always validated successfully.
  Sources: [^M3::p3::seg1]

- **Channel File 291, dated 2024-07-19, contains problematic content that causes an out-of-bounds read due to a validation bug.**
  Rationale: Reconciler pre-flag: input claims disagreed before merge.
  Sources: [^M1::p2::seg0] [^M2::p2::seg0] [^M6::seg24] [^M7::seg4] [^M8::seg1]

- **The falcon sensor's status is reported as crashed, rolled back, and running across multiple events on 2024-07-19.**
  Rationale: Reconciler pre-flag: input claims disagreed before merge.
  Sources: [^L1::evt_0006] [^L1::evt_0009] [^L1::evt_0012] [^L1::evt_0015] [^L1::evt_0018] [^L1::evt_0021] [^L1::evt_0024] [^L1::evt_0027] [^L1::evt_0030] [^L1::evt_0033] [^L1::evt_0036] [^L1::evt_0039] [^L1::evt_0042] [^L1::evt_0045] [^L1::evt_0048] [^L1::evt_0051]

- **The claims specify multiple unique event and host identifiers.**
  Rationale: Reconciler pre-flag: input claims disagreed before merge.
  Sources: [^L1::evt_0001] [^L1::evt_0003] [^L1::evt_0005] [^L1::evt_0006] [^L1::evt_0007] [^L1::evt_0009] [^L1::evt_0012] [^L1::evt_0015] [^L1::evt_0018] [^L1::evt_0019] [^L1::evt_0021] [^L1::evt_0022] [^L1::evt_0023] [^L1::evt_0024] [^L1::evt_0027] [^L1::evt_0029] [^L1::evt_0030] [^L1::evt_0033] [^L1::evt_0034] [^L1::evt_0036] [^L1::evt_0037] [^L1::evt_0039] [^L1::evt_0040] [^L1::evt_0041] [^L1::evt_0042] [^L1::evt_0045] [^L1::evt_0046] [^L1::evt_0048] [^L1::evt_0050] [^L1::evt_0051]

- **Multiple distinct host IDs are identified across the claims.**
  Rationale: Reconciler pre-flag: input claims disagreed before merge.
  Sources: [^L1::evt_0002] [^L1::evt_0003] [^L1::evt_0005] [^L1::evt_0007] [^L1::evt_0009] [^L1::evt_0012] [^L1::evt_0013] [^L1::evt_0015] [^L1::evt_0018] [^L1::evt_0019] [^L1::evt_0021] [^L1::evt_0022] [^L1::evt_0023] [^L1::evt_0024] [^L1::evt_0027] [^L1::evt_0029] [^L1::evt_0030] [^L1::evt_0031] [^L1::evt_0033] [^L1::evt_0036] [^L1::evt_0037] [^L1::evt_0039] [^L1::evt_0040] [^L1::evt_0042] [^L1::evt_0043] [^L1::evt_0045] [^L1::evt_0046] [^L1::evt_0048] [^L1::evt_0050] [^L1::evt_0051]

- **Sensor versions 7.09.0, 7.10.0, 7.11.0, and 7.11.1 are reported, with some systems running version 7.11 and above.**
  Rationale: Reconciler pre-flag: input claims disagreed before merge.
  Sources: [^L1::evt_0003] [^L1::evt_0006] [^L1::evt_0009] [^L1::evt_0012] [^L1::evt_0015] [^L1::evt_0018] [^L1::evt_0021] [^L1::evt_0024] [^L1::evt_0027] [^L1::evt_0030] [^L1::evt_0033] [^L1::evt_0036] [^L1::evt_0039] [^L1::evt_0042] [^L1::evt_0045] [^L1::evt_0048] [^L1::evt_0051] [^M1::p1::seg1] [^M1::p4::seg0] [^M7::seg0]

- **The sensor status is reported as crashed, running, and rolled back, indicating contradictory information.**
  Rationale: Reconciler pre-flag: input claims disagreed before merge.
  Sources: [^L1::evt_0003] [^L1::evt_0006] [^L1::evt_0009] [^L1::evt_0015] [^L1::evt_0018] [^L1::evt_0027] [^L1::evt_0030] [^L1::evt_0033] [^L1::evt_0051]

- **CrowdStrike protects critical organizations from sophisticated threats by integrating intelligence, securing endpoints/cloud, and leveraging the OODA loop, while also managing GDPR and impersonation risks.**
  Rationale: While the canonical claim that CrowdStrike protects organizations by integrating intelligence, securing endpoints/cloud, and leveraging the OODA loop is supported by the provided text (M3::p1::seg0, M3::p2::seg0, M3::p6::seg0), the final part of the claim regarding managing GDPR and impersonation risks is contradicted. The text indicates that CrowdStrike faced potential liability under GDPR regulations and was reported to have breached GDPR Article 32 following an incident (M6::seg4). Furthermore, CrowdStrike had to issue a warning that malicious actors might try to impersonate its staff (M6::seg21), suggesting a challenge or failure in managing impersonation risks rather than successfully mitigating them.
  Sources: [^M3::p1::seg0] [^M3::p2::seg0] [^M3::p6::seg0] [^M6::seg21] [^M6::seg4]

- **Delta Air Lines and CrowdStrike are engaged in dueling lawsuits following a July outage and related financial losses.**
  Rationale: Reconciler pre-flag: input claims disagreed before merge.
  Sources: [^M6::seg10] [^M6::seg21] [^M6::seg54] [^M6::seg55] [^M8::seg4]

- **A shareholder lawsuit alleges CrowdStrike made false statements about software testing, seeking damages for investors; CrowdStrike countersues to limit damages by contract.**
  Rationale: The evidence confirms that a shareholder lawsuit alleges CrowdStrike made false statements about software testing and seeks damages for investors. However, the claim inaccurately links CrowdStrike's countersuit to limit damages by contract with this shareholder lawsuit. The evidence specifies that CrowdStrike filed a countersuit to limit damages by contract in response to a lawsuit from Delta Air Lines, not the shareholder class action.
  Sources: [^M6::seg21] [^M8::seg4]

- **The control flow reads an invalid pointer into register r8, attempts a read, performs a NULL pointer check, and then takes the first jump.**
  Rationale: The evidence states that after reading the invalid pointer, the control flow first takes a jump, then performs a NULL pointer check, and only after that attempts a read. This contradicts the claim's asserted order where the read and NULL pointer check occur before the jump.
  Sources: [^M1::p12::seg0]

- **Conflicting claims state sensor content is either shipped with the sensor and not dynamically updated, or deployed via Channel Files by the Content Configuration System for updates.**
  Rationale: Reconciler pre-flag: input claims disagreed before merge.
  Sources: [^M1::p7::seg1] [^M7::seg0] [^M7::seg1] [^M7::seg2] [^M7::seg3]

- **There is a dispute regarding the stop code, with claims stating it is 0xDEADDEAD and others stating it is 0x00000050.**
  Rationale: Reconciler pre-flag: input claims disagreed before merge.
  Sources: [^L1::evt_0005] [^L1::evt_0023] [^L1::evt_0029] [^L1::evt_0050]

- **The faulting module varies among win32k.sys, csagent.sys, and ntoskrnl.exe.**
  Rationale: Reconciler pre-flag: input claims disagreed before merge.
  Sources: [^L1::evt_0002] [^L1::evt_0005] [^L1::evt_0023] [^L1::evt_0029] [^L1::evt_0050]

- **The delivery status is subject to conflicting claims regarding whether it is rolled back or delivered.**
  Rationale: Reconciler pre-flag: input claims disagreed before merge.
  Sources: [^L1::evt_0001] [^L1::evt_0007] [^L1::evt_0019] [^L1::evt_0022] [^L1::evt_0034] [^L1::evt_0037] [^L1::evt_0046]

- **Minidump paths are specified for events.**
  Rationale: Reconciler pre-flag: input claims disagreed before merge.
  Sources: [^L1::evt_0002] [^L1::evt_0041]

- **Rapid Response Content protects against evolving threats, but claims conflict on whether it is released rapidly or gradually.**
  Rationale: Reconciler pre-flag: input claims disagreed before merge.
  Sources: [^M1::p7::seg0] [^M3::p3::seg1] [^M3::p5::seg0] [^M7::seg0] [^M7::seg1]

- **A faulty Windows update causes machines to enter a bootloop, recovery mode, or triggers a Blue Screen of Death.**
  Rationale: The evidence indicates that a faulty update from CrowdStrike, an endpoint security vendor, was responsible for causing Windows machines to enter bootloops, recovery mode, or trigger a Blue Screen of Death. The claim states that a 'faulty Windows update' was the cause, which is contradicted by the source of the update described in the text.
  Sources: [^M6::seg1] [^M8::seg5]


## References

[^L1::evt_0001]: **channel_file_delivery** at 2024-07-19T04:06:49Z  - event_id: evt_0001 - host_id: host_def456 - channel_file_id: 291 -... — L1 (json)
[^L1::evt_0002]: **bsod_event** at 2024-07-19T05:00:57Z  - event_id: evt_0002 - host_id: host_jkl012 - stop_code: 0xDEADDEAD - faulting_m... — L1 (json)
[^L1::evt_0003]: **falcon_sensor_status** at 2024-07-19T04:23:44Z  - event_id: evt_0003 - host_id: host_yza567 - sensor_version: 7.11.1 -... — L1 (json)
[^L1::evt_0005]: **bsod_event** at 2024-07-19T06:17:59Z  - event_id: evt_0005 - host_id: host_jkl012 - stop_code: 0x00000050 - faulting_m... — L1 (json)
[^L1::evt_0006]: **falcon_sensor_status** at 2024-07-19T05:54:33Z  - event_id: evt_0006 - host_id: host_yza567 - sensor_version: 7.10.0 -... — L1 (json)
[^L1::evt_0007]: **channel_file_delivery** at 2024-07-19T05:15:57Z  - event_id: evt_0007 - host_id: host_bcd890 - channel_file_id: 291 -... — L1 (json)
[^L1::evt_0009]: **falcon_sensor_status** at 2024-07-19T04:58:47Z  - event_id: evt_0009 - host_id: host_ghi789 - sensor_version: 7.09.0 -... — L1 (json)
[^L1::evt_0012]: **falcon_sensor_status** at 2024-07-19T07:19:15Z  - event_id: evt_0012 - host_id: host_abc123 - sensor_version: 7.11.1 -... — L1 (json)
[^L1::evt_0013]: **channel_file_delivery** at 2024-07-19T05:43:21Z  - event_id: evt_0013 - host_id: host_def456 - channel_file_id: 291 -... — L1 (json)
[^L1::evt_0015]: **falcon_sensor_status** at 2024-07-19T04:12:30Z  - event_id: evt_0015 - host_id: host_def456 - sensor_version: 7.10.0 -... — L1 (json)
[^L1::evt_0018]: **falcon_sensor_status** at 2024-07-19T04:44:24Z  - event_id: evt_0018 - host_id: host_pqr678 - sensor_version: 7.09.0 -... — L1 (json)
[^L1::evt_0019]: **channel_file_delivery** at 2024-07-19T07:03:00Z  - event_id: evt_0019 - host_id: host_jkl012 - channel_file_id: 291 -... — L1 (json)
[^L1::evt_0021]: **falcon_sensor_status** at 2024-07-19T06:06:13Z  - event_id: evt_0021 - host_id: host_ghi789 - sensor_version: 7.11.1 -... — L1 (json)
[^L1::evt_0022]: **channel_file_delivery** at 2024-07-19T04:59:58Z  - event_id: evt_0022 - host_id: host_yza567 - channel_file_id: 291 -... — L1 (json)
[^L1::evt_0023]: **bsod_event** at 2024-07-19T05:02:32Z  - event_id: evt_0023 - host_id: host_abc123 - stop_code: 0x00000050 - faulting_m... — L1 (json)
[^L1::evt_0024]: **falcon_sensor_status** at 2024-07-19T04:18:04Z  - event_id: evt_0024 - host_id: host_mno345 - sensor_version: 7.10.0 -... — L1 (json)
[^L1::evt_0027]: **falcon_sensor_status** at 2024-07-19T05:07:20Z  - event_id: evt_0027 - host_id: host_ghi789 - sensor_version: 7.09.0 -... — L1 (json)
[^L1::evt_0029]: **bsod_event** at 2024-07-19T04:59:53Z  - event_id: evt_0029 - host_id: host_pqr678 - stop_code: 0xDEADDEAD - faulting_m... — L1 (json)
[^L1::evt_0030]: **falcon_sensor_status** at 2024-07-19T07:26:22Z  - event_id: evt_0030 - host_id: host_def456 - sensor_version: 7.11.0 -... — L1 (json)
[^L1::evt_0031]: **channel_file_delivery** at 2024-07-19T06:51:20Z  - event_id: evt_0031 - host_id: host_ghi789 - channel_file_id: 291 -... — L1 (json)
[^L1::evt_0033]: **falcon_sensor_status** at 2024-07-19T06:07:48Z  - event_id: evt_0033 - host_id: host_bcd890 - sensor_version: 7.09.0 -... — L1 (json)
[^L1::evt_0034]: **channel_file_delivery** at 2024-07-19T07:05:45Z  - event_id: evt_0034 - host_id: host_abc123 - channel_file_id: 291 -... — L1 (json)
[^L1::evt_0036]: **falcon_sensor_status** at 2024-07-19T05:20:08Z  - event_id: evt_0036 - host_id: host_def456 - sensor_version: 7.11.1 -... — L1 (json)
[^L1::evt_0037]: **channel_file_delivery** at 2024-07-19T04:00:53Z  - event_id: evt_0037 - host_id: host_vwx234 - channel_file_id: 291 -... — L1 (json)
[^L1::evt_0039]: **falcon_sensor_status** at 2024-07-19T07:49:49Z  - event_id: evt_0039 - host_id: host_mno345 - sensor_version: 7.10.0 -... — L1 (json)
[^L1::evt_0040]: **channel_file_delivery** at 2024-07-19T07:28:12Z  - event_id: evt_0040 - host_id: host_pqr678 - channel_file_id: 291 -... — L1 (json)
[^L1::evt_0041]: **bsod_event** at 2024-07-19T07:32:37Z  - event_id: evt_0041 - host_id: host_yza567 - stop_code: 0x00000050 - faulting_m... — L1 (json)
[^L1::evt_0042]: **falcon_sensor_status** at 2024-07-19T04:05:19Z  - event_id: evt_0042 - host_id: host_vwx234 - sensor_version: 7.11.0 -... — L1 (json)
[^L1::evt_0043]: **channel_file_delivery** at 2024-07-19T05:05:23Z  - event_id: evt_0043 - host_id: host_mno345 - channel_file_id: 291 -... — L1 (json)
[^L1::evt_0045]: **falcon_sensor_status** at 2024-07-19T07:27:41Z  - event_id: evt_0045 - host_id: host_def456 - sensor_version: 7.10.0 -... — L1 (json)
[^L1::evt_0046]: **channel_file_delivery** at 2024-07-19T06:30:07Z  - event_id: evt_0046 - host_id: host_vwx234 - channel_file_id: 291 -... — L1 (json)
[^L1::evt_0048]: **falcon_sensor_status** at 2024-07-19T07:14:40Z  - event_id: evt_0048 - host_id: host_jkl012 - sensor_version: 7.09.0 -... — L1 (json)
[^L1::evt_0050]: **bsod_event** at 2024-07-19T05:07:41Z  - event_id: evt_0050 - host_id: host_def456 - stop_code: 0xDEADDEAD - faulting_m... — L1 (json)
[^L1::evt_0051]: **falcon_sensor_status** at 2024-07-19T06:40:38Z  - event_id: evt_0051 - host_id: host_abc123 - sensor_version: 7.10.0 -... — L1 (json)
[^M1::p12::seg0]: `1: kd> !pte ffffd603`0000006a`   `VA ffffd6030000006a PXE at FFFFFE7F3F9FCD60    PPE at FFFFFE7F3F9AC060    PDE at FFFF... — M1 (pdf)
[^M1::p1::seg1]: is behavioral heuristics, separate and distinct from CrowdStrike’s on-sensor AI prevention and detection capabilities.... — M1 (pdf)
[^M1::p2::seg0]: standard Sensor Content development processes and was integrated into the sensor to prepare for utilization in the field... — M1 (pdf)
[^M1::p2::seg1]: valuated, specifying a comparison against the 21st input value. The Content Interpreter expected only 20 values. Therefo... — M1 (pdf)
[^M1::p3::seg0]: ## **FINDINGS AND MITIGATIONS**   **1. The number of fields in the IPC Template Type was not validated at sensor compile... — M1 (pdf)
[^M1::p4::seg0]: are being backported to all Windows sensor versions 7.11 and above through a sensor software hotfix release. This releas... — M1 (pdf)
[^M1::p5::seg0]: Additionally, all future Template Types include test cases with additional scenarios that better reflect production usag... — M1 (pdf)
[^M1::p5::seg1]: test and was validated for use, and a Template Instance was released to production as part of a Rapid Response Content... — M1 (pdf)
[^M1::p6::seg0]: ## **Mitigation: Update Content Configuration System test procedures**   The Content Configuration System has been updat... — M1 (pdf)
[^M1::p6::seg1]: **INDEPENDENT THIRD-PARTY REVIEW**   CrowdStrike has engaged two independent third-party software security vendors to c... — M1 (pdf)
[^M1::p7::seg0]: ## **TECHNICAL DETAILS**   ## **Background and Terminology**   CrowdStrike delivers security content configuration updat... — M1 (pdf)
[^M1::p7::seg1]: nnel file.   - **Content Validator** : Checks the validity of channel files against their definition in the Template Typ... — M1 (pdf)
[^M2::p1::seg0]: ## Executive Summary: Root Cause Analysis — Channel File 291   _**This document provides an executive summary of the fin... — M2 (pdf)
[^M2::p1::seg1]: On March 5, 2024, following a successful stress test, the first Rapid Response Content for Channel File 291 was released... — M2 (pdf)
[^M2::p2::seg0]: ## _**What We Did and What’s Next**_   Based on the findings in the RCA, here are some of the actions CrowdStrike has ta... — M2 (pdf)
[^M3::p1::seg0]: ## **United States House of Representatives Committee on Homeland Security Subcommittee on Cybersecurity and Infrastruct... — M3 (pdf)
[^M3::p1::seg1]: More broadly, I want to underscore that this was not a cyberattack from foreign threat actors. The incident was caused b... — M3 (pdf)
[^M3::p2::seg0]: I look forward to our discussion today about what happened, our subsequent diligent focus on restoring customer systems,... — M3 (pdf)
[^M3::p2::seg1]: complexity of attacks continues to increase as a reaction to defenders’ postures. My particular work at CrowdStrike is... — M3 (pdf)
[^M3::p3::seg1]: ghout its entire software development and configuration information creation processes. As part of these testing and val... — M3 (pdf)
[^M3::p4::seg0]: 2. **Testing** . During the development and testing phases, the scenarios tested did not include cases where the final i... — M3 (pdf)
[^M3::p5::seg0]: 3. **Customer Control** . We have provided customers with additional controls over the deployment of configuration updat... — M3 (pdf)
[^M3::p6::seg0]: Korean adversaries maintained a consistently high tempo throughout 2023. Their activity continued to focus on financial... — M3 (pdf)
[^M4::seg1]: og post, CrowdStrike describes the root cause as a memory safety issue—specifically a read out-of-bounds access violatio... — M4 (web)
[^M5::seg1]: es customers to “follow the Tech Alerts for latest updates as they happen.” - A “Preliminary Incident Review,” which pro... — M5 (web)
[^M6::seg0]: --- title: 2024 CrowdStrike-related IT outages - Wikipedia url: https://en.wikipedia.org/wiki/2024_CrowdStrike-related_I... — M6 (web)
[^M6::seg1]: d by CrowdStrike to its clients to enable their computers to address new threats.[12]  CrowdStrike's own post-incident i... — M6 (web)
[^M6::seg10]: n 23 July, Secretary Buttigieg estimated that over 500,000 passengers had been affected by Delta flight cancellations.[1... — M6 (web)
[^M6::seg11]: llion).[137] Delta also estimated that around 1.3 million passengers had been affected by the flight cancellations.[138]... — M6 (web)
[^M6::seg2]: 09:45 UTC, Kurtz confirmed that the fix was deployed[26][27] and that the problem was not the result of a cyberattack.[8... — M6 (web)
[^M6::seg21]: briefly.[251]  In Sweden, the Malmberget mine was evacuated as a precaution.[252] Tickets for soccer games could not be... — M6 (web)
[^M6::seg23]: he incident.[273]  India's Minister of Information and Technology Ashwini Vaishnav said that the government was in touch... — M6 (web)
[^M6::seg24]: of dollars in revenue he said the company had lost in the incident.[285]  Chinese cybersecurity companies such as 360 Se... — M6 (web)
[^M6::seg25]: t are household names".[294] Security experts suggested more redundancy to avoid single points of failure,[292] wider us... — M6 (web)
[^M6::seg29]: 19 July 2024). "CrowdStrike Falcon blue screen issue updates". *Eye*. Retrieved 19 July 2024.`{{cite web}}`  : CS1 maint... — M6 (web)
[^M6::seg3]: the issue.[38]  Outages were experienced worldwide,[2][39][40] reflecting the wide use of Microsoft Windows and CrowdStr... — M6 (web)
[^M6::seg31]: re". *Ars Technica*. Retrieved 21 July 2024.`{{cite web}}`  : CS1 maint: deprecated archival service (link) - "Massive o... — M6 (web)
[^M6::seg33]: boss admits outage could take time to fix". *BBC News*. 19 July 2024. Archived from the original on 19 July 2024. Retri... — M6 (web)
[^M6::seg34]: nal on 19 July 2024. Retrieved 19 July 2024. - "Global Microsoft outage hits Hong Kong airport, forcing manual check-in"... — M6 (web)
[^M6::seg35]: July 2024. - Fuentes, Arthur (19 July 2024). "Microsoft probing outage reports; some PH firms report IT disruption". *AB... — M6 (web)
[^M6::seg36]: one 192 so far". *The Times of India*. 19 July 2024. Archived from the original on 19 July 2024. Retrieved 19 July 2024.... — M6 (web)
[^M6::seg39]: ". *News 24/7*(in Greek). 19 July 2024. Archived from the original on 20 July 2024. Retrieved 19 July 2024. - "IT outage... — M6 (web)
[^M6::seg4]: liability to "fees paid", effectively a refund. Larger customers may have negotiated different terms.[52]  In the EU, i... — M6 (web)
[^M6::seg40]: . "Thousands stuck at Atlanta airport overnight. Travel mess could last days". *The Atlanta Journal-Constitution*. Archi... — M6 (web)
[^M6::seg42]: lays at SFO, Bay Area avoids worst of the chaos". *The San Francisco Standard*. Archived from the original on 20 July 20... — M6 (web)
[^M6::seg43]: ited". *BNN Bloomberg*. Archived from the original on 6 August 2024. Retrieved 9 August 2024. - Yanko, Adir (19 July 202... — M6 (web)
[^M6::seg45]: worth, Jon; El-Bawab, Nadine (21 July 2024). "Global IT outage: 24 hours later and impacts are still being seen across t... — M6 (web)
[^M6::seg47]: ada Child Benefit payments may be delayed by global IT outage, says federal government". CBC News. Archived from the ori... — M6 (web)
[^M6::seg48]: on 19 July 2024. Retrieved 19 July 2024. - Ryan, Cathal (19 July 2024). "Global IT outage: Flights delayed at Dublin Ai... — M6 (web)
[^M6::seg49]: uly 2024. Retrieved 19 July 2024. - Rose, Marni (19 July 2024). "CrowdStrike outage shuts down hospital operations". *Ne... — M6 (web)
[^M6::seg51]: ly 2024. - "Companies around the world hit by Microsoft outage". *Financial Times*. 19 July 2024. Archived from the orig... — M6 (web)
[^M6::seg52]: ://bouyguestelecom.fr ou sur l'application Bouygues Telecom. Merci de votre compréhension" (Tweet). Retrieved 19 July 20... — M6 (web)
[^M6::seg53]: News*. 19 July 2024. Archived from the original on 19 July 2024. Retrieved 19 July 2024. - Cerullo, Megan (19 July 2024)... — M6 (web)
[^M6::seg54]: på grund av it-problem". *SVT Nyheter*(in Swedish). Archived from the original on 25 July 2024. Retrieved 19 July 2024.... — M6 (web)
[^M6::seg55]: hes Lawsuit Against CrowdStrike Over July Outage". *www.asisonline.org*. Retrieved 29 July 2025. - "CrowdStrike-Delta le... — M6 (web)
[^M6::seg57]: Windows Central*. Retrieved 25 July 2024.`{{cite web}}`  : CS1 maint: deprecated archival service (link) - Warrender, Em... — M6 (web)
[^M6::seg58]: larke, Tom (19 July 2024). "Serious questions to answer after what could be the biggest IT outage in history". *Sky News... — M6 (web)
[^M7::seg0]: --- title: Falcon Content Update Preliminary Post Incident Report | CrowdStrike url: https://www.crowdstrike.com/en-us/b... — M7 (web)
[^M7::seg1]: id Response Content* that is designed to respond to the changing threat landscape at operational speed.  The issue on Fr... — M7 (web)
[^M7::seg2]: se Content  Rapid Response Content is used to perform a variety of behavioral pattern-matching operations on the sensor... — M7 (web)
[^M7::seg3]: o create Template Instances, which are validated and deployed to the sensor through a mechanism called Channel Files. Th... — M7 (web)
[^M7::seg4]: validated for use.  Template Instance Release via Channel File 291: On March 05, 2024, following the successful stress t... — M7 (web)
[^M7::seg5]: t Deployment **  - Implement a staggered deployment strategy for Rapid Response Content in which updates are gradually d... — M7 (web)
[^M8::seg1]: issue.  Falcon hooks into the Microsoft Windows OS as a Windows kernel process. The process has high privileges, giving... — M8 (web)
[^M8::seg2]: ued a preliminary Post Incident Review (PIR). According to the PIR, there was a flaw in CrowdStrike's Content Validator... — M8 (web)
[^M8::seg3]: mentation. - A new "system of concentric rings" approach for rolling out updates has been implemented. - Customers can n... — M8 (web)
[^M8::seg4]: Multiple media and broadcast outlets around the world, including British broadcaster Sky News, were taken off the air b... — M8 (web)
[^M8::seg5]: o not the same in macOS or Linux. Those OSes have different integration points to limit potential risk.  However, there... — M8 (web)
[^M8::seg6]: It was initially estimated that it could potentially take months for some organizations to entirely recover all affect... — M8 (web)
[^M8::seg7]: # Develop and document manual workarounds  Manual workarounds ensure critical business processes can continue even when... — M8 (web)
