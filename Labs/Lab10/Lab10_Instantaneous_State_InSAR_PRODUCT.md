# Instantaneous State InSAR product brief

## Question and user

Has the relative line of sight position between two radar scatterers moved away from its recent baseline? I want a monitoring analyst to see the latest estimate and decide whether to inspect the observations for that arc.

## Inputs and calculation

My worked example is the Sentinel‑1 arc in the Amsterdam study. It connects the base scatterer PS i to the companion scatterer PS j in Figure 5. I use an initial stack to establish the reference and starting state. For each eligible acquisition, I use the phase difference for that arc, relative to the reference acquisition, to update the position and velocity estimates. [Wang et al. (2026), Section IV and Figure 7](https://repository.tudelft.nl/file/File_ff5a634a-1db7-4562-8b6d-d677c65356ed?preview=1#page=10)

## Output

I will publish a time series of relative line of sight position in mm for this arc, with the most recent usable acquisition marked. I can add instantaneous velocity in mm/year as a second panel. In my export, positive position means an increase in radar range at PS j relative to PS i and to the reference acquisition. The published plots use the paper’s axes.

I will save one row per update with the arc ID, acquisition time in UTC, reference acquisition, position and its estimated uncertainty in mm, and the producing attempt ID. The attempt links to the input scene, processing settings and QC evidence.

## Update rule

I can update the time series when a new acquisition on the same Sentinel‑1 track covers both scatterers, aligns to the reference grid and passes the quality check. If the scene is late or flagged, I keep the last accepted result visible with its date, age and the reason for the gap. If I show a prediction, I label it and give the date of the last acquisition used in the estimate.

## Quality rule

A change in the radar return at either scatterer can make the phase noisy. I will record normalized median amplitude dispersion (NMAD) for both scatterers using the amplitude history available at that epoch. My trial rule is to hold the update for review if either NMAD is 0.13 or higher or the metric is unavailable. The paper used 0.13 to select scatterers at initialization. I will test whether it is a useful review threshold for later epochs by comparing a quiet interval with the 2017–2018 interval in Figure 6. I will inspect the reduced phase and nearby arcs when this check flags a result. [Wang et al. (2026), Section IV.A](https://doi.org/10.1109/TGRS.2026.3681072)

## First result

I would show the orange position series in Figure 7(a) and point to the change around 2017 and 2018. My first repeatable output will be a plot from my own saved estimates for one arc, linked to the source acquisition and its QC record. [Published example](https://repository.tudelft.nl/file/File_ff5a634a-1db7-4562-8b6d-d677c65356ed?preview=1#page=10)

## Optional alarm

I would email the analyst when two consecutive acquisitions pass QC and both position estimates are at least 5 mm above or both are at least 5 mm below the median of the three accepted updates before the first crossing. I keep that baseline fixed while confirming the change. The 5 mm value is a trial setting for replay. I would check it against typical variability and estimated uncertainty before using it routinely. A missed acquisition or an update held for QC interrupts confirmation.

The requested action is to open the QC detail, inspect the phase and amplitude history, and compare nearby arcs. The report can generate one message when the event opens. I will preview it locally first and replay the same report to check that the event appears once. A late scene could have a separate message to the person who checks discovery and processing.

> InSAR review requested for {arc_id}, {acquisition_utc}. Two accepted updates are {direction} the baseline by at least 5 mm. Inspect the phase and nearby arcs. QC detail {report_link_or_attempt_id}.
