#!/bin/bash
#
# This script will import the following CSV's into the database
#
# There is made a separation between 'Commandments' and 'Media'.
#
# The 'Commandments' is a CSV with all:
# - Walk as Jesus
# - Bible references
# - Questions
# - Quotes
# Commandments CSV source is stored in a git submodule with its origin from [data/biblereferences/commandments.csv](https://github.com/walkasjesus/walkasjesus_biblereferences)
#
# The 'Media' is a CSV with all:
# - Songs, Blogs, Movies, Drawings, Pictures, Superbook, etc.
#   Based on their:
# -- language
# -- target audience
# Media CSV source is stored in a git submodule with its origin from [data/media/media.csv](https://github.com/walkasjesus/walkasjesus_media)
# Set NO_COLOR to disable terminal colors; log files remain uncolored.

set -eo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/script_output.sh"

if [[ -f ./venv/Scripts/activate ]]; then
	source ./venv/Scripts/activate
elif [[ -f ./venv/bin/activate ]]; then 
	source ./venv/bin/activate
else
	echo "ERROR: cannot find environment binary" | colorize_status
fi

# If Linux based servers. This is the preferred Operating System.
if which tee > /dev/null 2>&1 && which date > /dev/null 2>&1; then
	DELETE_DATABASE=false
	QUIET=false
	FORCE=false
	lom_source=data/lawofmessiah/filter_output/collected_ids_titles.yaml
	today=$(date +%Y%m%d)
	start=$(date '+%Y-%m-%d %H:%M:%S')
	log=log/commandments.${today}.log
	cur=$(dirname "$(realpath $0)")
	database=jcdatabase
	rsakey=/home/jesuscommandments/.ssh/id_rsa

	# Parse some options
	while getopts 'dqf' OPTION; do
	case "$OPTION" in
		d)
		DELETE_DATABASE=true
		;;
		q)
		QUIET=true
		;;
		f)
		FORCE=true
		;;
		*)
		echo "Script usage: $(basename $0) [-d] [-q] [-f]" >&2
		echo "   -d will DELETE the commandments and media resources from the current database and IMPORT the upstream CSV!"
		echo "   -q will run this script quiet, without warnings!"
		echo "   -f will force to update the import, even if the remote origin master branch is up-to-date"
		exit 1
		;;
	esac
	done
	if [[ $(echo ${DELETE_DATABASE}) == "true" ]]; then
		echo "You are about to DELETE the commandments and media resources from the current database and IMPORT the upstream CSV" | colorize_status
	else
		echo "WARNING: You will not delete the current database, this means that changes or deleted items won't be updated and that duplicate items can arise" | colorize_status
	fi
	if [[ $(echo ${QUIET}) == "false" ]]; then
		read -p "Are you sure? " -n 1 -r
		echo ""
		if [[ ! $REPLY =~ ^[Yy]$ ]]
		then
			exit 1
		fi
	fi

	# Setup SSH agent to connect to Github
	# eval $(ssh-agent)
	# ssh-add ${rsakey}

	# Check and get latest Master branch repository
	# COMMANDMENTS_UPTODATE=false
	# cd "${cur}/data/biblereferences"
	# commandments_repository=git@github.com:walkasjesus/walkasjesus_biblereferences.git
	# current_repository=$(git remote -v | grep push | awk '{print $2}')
	# if [[ $(echo ${current_repository}) != "${commandments_repository}" ]]; then
	# 	git remote remove origin
	# 	git remote add origin ${commandments_repository}
	# fi
	# # Check if we have a clean git status
	# if git status; then
	# 	git checkout master
	# 	git pull origin master 2>&1 | grep "Already up to date" && COMMANDMENTS_UPTODATE=true
	# else
	# 	echo "ERROR: No clean git status! Please invesigate why" | tee -a ${log}
	# 	exit 1
	# fi

	# Import the checked-out local media source without modifying Git remotes.
	MEDIA_UPTODATE=false
	# Check if we have a clean git status
	# if git status; then
	# 	git checkout master
	# 	git pull origin master 2>&1 | grep "Already up to date" && MEDIA_UPTODATE=true
	# else
	# 	echo "ERROR: No clean git status! Please invesigate why" | tee -a ${log}
	# 	exit 1
	# fi

	cd "${cur}"
	if [[ $(echo $DELETE_DATABASE) == "true" ]]; then
		if mysqldump $database > /root/mysqldump_$database_$today.sql | tee -a ${log}; then
			echo "INFO: Succesfully backuped $database to /root/mysqldump_${database}_${today}.sql" | tee -a ${log} | colorize_status
			TABLES=$(mysql jcdatabase -e "show tables;" | grep walkasjesus_app)
			echo "Now deleting data from walkasjesus_app tables" | tee -a ${log}
			IFS=$'\n'
			for table in ${TABLES}; do
				mysql $database -e "SET FOREIGN_KEY_CHECKS = 0; DELETE FROM $table; SET FOREIGN_KEY_CHECKS = 1"
			done
		else
			echo "ERROR: Mysqldump was not successful. Please investigate why. Now exiting." | tee -a ${log} | colorize_status
			exit 1
		fi
	fi

	# Import the Commandments CSV
	cd "${cur}"
	echo "INFO: ${start} - Start importing Commandments" | tee -a ${log} | colorize_status
	python3 manage.py import_commandments data/biblereferences/commandments.csv | tee -a ${log}
	end=$(date '+%Y-%m-%d %H:%M:%S')
	echo "INFO: ${end} - Ended importing Commandments" | tee -a ${log} | colorize_status
	echo "INFO: ${start} - Start importing Lessons" | tee -a ${log} | colorize_status
	python3 manage.py import_lessons data/biblereferences/lessons.csv | tee -a ${log}
	end=$(date '+%Y-%m-%d %H:%M:%S')
	echo "INFO: ${end} - Ended importing Lessons" | tee -a ${log} | colorize_status
	echo "INFO: ${start} - Start importing Law of Messiah" | tee -a ${log} | colorize_status
	python3 manage.py import_law_of_messiah --source "${lom_source}" | tee -a ${log}
	echo "INFO: ${start} - Start importing Law of Messiah drawings" | tee -a ${log} | colorize_status
	python3 manage.py import_law_of_messiah_drawings --filename-prefix jv_waj_lom_ | tee -a ${log}
	end=$(date '+%Y-%m-%d %H:%M:%S')
	echo "INFO: ${end} - Ended importing Law of Messiah drawings" | tee -a ${log} | colorize_status
	echo "INFO: ${start} - Start importing Maimonides commandments" | tee -a ${log} | colorize_status
	python3 manage.py import_maimonides | tee -a ${log}
	end=$(date '+%Y-%m-%d %H:%M:%S')
	echo "INFO: ${end} - Ended importing Maimonides commandments" | tee -a ${log} | colorize_status
	end=$(date '+%Y-%m-%d %H:%M:%S')
	echo "INFO: ${end} - Ended importing Law of Messiah" | tee -a ${log} | colorize_status

	# Import the Media CSV
	cd "${cur}"
	if [[ $(echo $MEDIA_UPTODATE) == "false" || $(echo $FORCE) == "true" ]]; then
		echo "INFO: ${start} - Start importing Media Resources" | tee -a ${log} | colorize_status
		python3 manage.py import_media data/media/media.csv | tee -a ${log}
		end=$(date '+%Y-%m-%d %H:%M:%S')
		echo "INFO: ${end} - Ended importing Media Resources" | tee -a ${log} | colorize_status
	else
		echo "INFO: - Media Resources allready up-to-date. Skipping import." | tee -a ${log} | colorize_status
	fi

	echo "INFO: ${start} - Start importing SWORD commentaries" | tee -a ${log} | colorize_status
	python3 manage.py import_sword_commentaries | tee -a ${log}
	end=$(date '+%Y-%m-%d %H:%M:%S')
	echo "INFO: ${end} - Ended importing SWORD commentaries" | tee -a ${log} | colorize_status

# Other Operating Systems like Windows
else
	lom_source=data/lawofmessiah/filter_output/collected_ids_titles.yaml
	echo "INFO: Start importing Commandments" | colorize_status
	python3 manage.py import_commandments data/biblereferences/commandments.csv
	echo "INFO: Ended importing Commandments" | colorize_status
	echo "INFO: Start importing Lessons" | colorize_status
	python3 manage.py import_lessons data/biblereferences/lessons.csv
	echo "INFO: Ended importing Lessons" | colorize_status
	echo "INFO: Start importing Law of Messiah" | colorize_status
	python3 manage.py import_law_of_messiah --source "${lom_source}"
	echo "INFO: Start importing Law of Messiah drawings" | colorize_status
	python3 manage.py import_law_of_messiah_drawings --filename-prefix jv_waj_lom_
	echo "INFO: Ended importing Law of Messiah drawings" | colorize_status
	echo "INFO: Start importing Maimonides commandments" | colorize_status
	python3 manage.py import_maimonides
	echo "INFO: Ended importing Maimonides commandments" | colorize_status
	echo "INFO: Ended importing Law of Messiah" | colorize_status

	echo "INFO: Start importing Media Resources" | colorize_status
	python3 manage.py import_media data/media/media.csv
	echo "INFO: Ended importing Media Resources" | colorize_status

	echo "INFO: Start importing SWORD commentaries" | colorize_status
	python3 manage.py import_sword_commentaries
	echo "INFO: Ended importing SWORD commentaries" | colorize_status
fi
