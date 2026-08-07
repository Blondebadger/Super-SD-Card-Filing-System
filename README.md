# Super-SD-Card-Reader
Multi SD card reader used to automate the upload and saving of sound files in a consistent way across all projects. Then using outputs from this process produce a dashboard that tracks data upload and processing in a clear and concise way. Eventually package into a UI for people throughout the company to utilise. 

**What the project does**
The project aims to use a script to run a multi SD card reader to upload tens of thousands of sound files in a logical and consistent way across ~50+ projects. 
The script will use the metadata from the sound files to find the project number, 1st date of deployment and the unit number. There will be multiple units deployed at each site and there will be multiple deployments at each site. Most often one deployment per month but sometimes two. 

**The script needs to** 
1 - scan the connected drives for sound files
2 - identify the meta data. Standardise the metadata.
3 - identify whether it needs to create a pathway or use existing file paths
4 - Have built in fail safes (skip inaccessible files, retry uploads if network drops)
5 - Display useful info like a progress bar for uploads.
6 - Secondary script to delete the data off of the sd cards once the data is uploaded. QA needed and manual confirmation required to ensure upload is complete!
7 - Produce a dry run before running showing where everything will be filed and any anomalies that are present
8 - log anomalies and log uploads for dashboard 

The final file path will be 
Specific drive (e.g sound files drive) > year (e.g. 2026) > project number (e.g. 13334) > Survey type (e.g. 'Static detector') > Deployment number and date (e.g. 01 - January 13.01.26) > U11 - Unit 11 > .wav and .txt files

The meta data is in the following format 
'8416U2_20251020_000215.wav'
From this the first 4 or 5 digits are the project number. The code needs to standardise this to five digits e.g. 08416.
The unit number is listed here as 'U2' it can also be U36 for example. The script should normalise this to 'U02'
The _ denotes the start of the date in the format YYYYMMDD
The next _ deontes the start of the time of the recording in the format HHMMSS

The next part is the hardest part I am trying to solve. 
The units that record the sound files have 2 SD card slots. When the first is full, information is recorded onto the second SD card. 
The reason this proves a challenge is because the first file on SD card A will be the date of deployment. The first file on SD Card B will be maybe 3 of 4 days after the first date on SD card A.
The recordings are all a part of the same deployment and as such all need to be included within the deployment folder but they have a different first date.
My logic was to use the month however with multiple deployments within the same month this option is ruled out. 
My latest idea is to get the software to ignore upto a 2 day gap in recordings and read this as the same deployment. A gap bigger than two consistent days is to be seen as a separate deployment and should be listed as such. 

**Why the project is useful**
The project will be useful as this will save a lot of time and standardise how people are uploading and saving files. 
Some people were using the date the unit was deployed in the file name, some people were using the date the unit was collected in. The format was different and it made finding the relevent folder difficult and time consuming when trying to report on the results. examples I've seen. april 01, 01-april 13.04.25, 18.04.25, 18.04.25 april
Basically it will be more effecient and standardised and faster to upload the data. 

**Where users can help with your project**
Reviewing the code I have written and offering suggestions / any help at all to make the code as easy to read / fix in a consistent way. 
This has basically been entirely written by prompting chat GPT :( 
I have tried by best to prompt it in a logical way and solve errors I was getting.
I've made it explain what is has done and why it has done it so I have learned a few basic bits.
On the plus side this has opened my eyes to how I can utilise code in my work flow and begin to automate processes usding python, VBA in excel and modelling / python in QGIS.
I have started to learn python and I am undertaking QGIS courses so I can start to code myself as it is just problem solving and I'm really enjoying the process! 
I am using Visual Studio Code as the IDE and have used the 'pylint' plugin to try and catch errors / poor formatting. 

Please and thank you in advance :)

**Who maintains and contributes to the project**
At present it will just be myself running the code and uploading all of the data until all the errors have been caught and other people can use the software.
