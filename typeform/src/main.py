#!/usr/bin/env python3
"""
Typeform to Tallyfy Migration Orchestrator
Coordinates the 5-phase migration process
"""

import os
import sys
import logging
import json
import argparse
from datetime import datetime
from typing import Dict, Any, List, Optional
import time

# Add parent directory to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.api.typeform_client import TypeformClient
from src.api.tallyfy_client import TallyfyClient
from src.api.ai_client import AIClient
from src.transformers.field_transformer import FieldTransformer
from src.transformers.template_transformer import TemplateTransformer
from src.transformers.instance_transformer import InstanceTransformer
from src.transformers.user_transformer import UserTransformer
from src.utils.checkpoint_manager import CheckpointManager
from src.utils.validator import MigrationValidator
from src.utils.error_handler import ErrorHandler
from src.utils.logger_config import setup_logger

# The repo root holds the shared package; the sys.path line above only adds the
# typeform vendor root, so `import shared` would fail without this.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from shared.kickoff_fields import KickoffFieldCache, KickoffFieldError
from shared.missing_members import add_invite_switch, dry_run_is_set, one_per_person
from shared.tallyfy_queries import refusal_reason
from shared.templates import left_out

logger = setup_logger(__name__)


class TypeformMigrator:
    """Main orchestrator for Typeform to Tallyfy migration"""
    
    def __init__(self, config: Dict[str, Any]):
        """Initialize migrator with configuration"""
        self.config = config
        self.dry_run = config.get('dry_run', False)
        
        # Initialize clients
        self.typeform = TypeformClient(config['typeform_api_key'])
        self.tallyfy = TallyfyClient(
            api_key=config['tallyfy_api_key'],
            organization=config['tallyfy_org_id']
        )
        
        # Initialize AI client (optional)
        self.ai_client = None
        if config.get('anthropic_api_key'):
            self.ai_client = AIClient(config['anthropic_api_key'])
        
        # Initialize transformers
        self.field_transformer = FieldTransformer(self.ai_client)
        self.template_transformer = TemplateTransformer(
            self.field_transformer,
            self.ai_client
        )
        self.instance_transformer = InstanceTransformer(self.ai_client)

        # Kick-off field definitions per template, fetched once and reused. The
        # launch payload must be keyed by each field's timeline_id, which only
        # the target template knows.
        self.kickoff_fields = KickoffFieldCache(self.tallyfy)
        self.user_transformer = UserTransformer()
        self.left_out = []  # What Tallyfy does not get of each template, for the report.
        self.missing_members = self.tallyfy.missing_members(
            config.get('invite_missing_members', False), self.dry_run
        )
        
        # Initialize utilities
        self.checkpoint = CheckpointManager(
            config.get('migration_id', f"typeform_{datetime.now().strftime('%Y%m%d_%H%M%S')}"),
            config.get('checkpoint_file', 'typeform_migration.db')
        )
        self.validator = MigrationValidator(self.typeform, self.tallyfy)
        self.error_handler = ErrorHandler()
        
        # Migration state
        self.migration_id = f"typeform_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        self.stats = {
            'start_time': datetime.now(),
            'forms_migrated': 0,
            'responses_found': 0,
            'responses_migrated': 0,
            'users_migrated': 0,
            'errors': []
        }
        
        logger.info(f"Typeform migrator initialized - Migration ID: {self.migration_id}")
    
    def migrate(self) -> Dict[str, Any]:
        """Execute full 5-phase migration"""
        logger.info("="*50)
        logger.info("Starting Typeform to Tallyfy Migration")
        logger.info(f"Mode: {'DRY RUN' if self.dry_run else 'LIVE'}")
        logger.info(f"AI Enhancement: {'ENABLED' if self.ai_client else 'DISABLED'}")
        logger.info("="*50)
        
        try:
            # Phase 1: Discovery
            discovery_data = self.phase1_discovery()
            
            # Phase 2: Users
            user_mapping = self.phase2_users(discovery_data)
            
            # Phase 3: Templates (Forms)
            template_mapping = self.phase3_templates(discovery_data)
            self.create_guests(discovery_data, template_mapping)
            
            # Phase 4: Instances (Responses)
            instance_mapping = self.phase4_instances(discovery_data, template_mapping)
            
            # Phase 5: Validation
            validation_results = self.phase5_validation(
                user_mapping,
                template_mapping,
                instance_mapping
            )
            
            # Generate final report
            report = self.generate_report(validation_results)
            
            logger.info("="*50)
            logger.info("Migration Completed Successfully!")
            logger.info("="*50)
            
            return report
            
        except Exception as e:
            logger.error(f"Migration failed: {e}")
            self.stats['errors'].append(str(e))
            raise
    
    def phase1_discovery(self) -> Dict[str, Any]:
        """Phase 1: Discover Typeform workspace"""
        logger.info("\n" + "="*50)
        logger.info("PHASE 1: DISCOVERY")
        logger.info("="*50)
        
        # Check for checkpoint
        checkpoint_data = self.checkpoint.get_checkpoint('discovery', 'mapping', 'all')
        if checkpoint_data and checkpoint_data.get('data'):
            logger.info("Resuming from discovery checkpoint")
            return checkpoint_data['data']
        
        discovery = {
            'timestamp': datetime.now().isoformat(),
            'workspaces': [],
            'forms': [],
            'total_responses': 0,
            'workspace_members': [],
            'themes': [],
            'images': [],
            'webhooks': [],
            'statistics': {}
        }
        
        try:
            # Get workspaces
            logger.info("Fetching workspaces...")
            workspaces = self.typeform.get_workspaces()
            discovery['workspaces'] = workspaces.get('items', [])
            logger.info(f"Found {len(discovery['workspaces'])} workspaces")
            
            # Get themes (for styling reference)
            logger.info("Fetching themes...")
            try:
                themes = self.typeform.get_themes()
                discovery['themes'] = themes.get('items', [])
                logger.info(f"Found {len(discovery['themes'])} themes")
            except Exception as e:
                logger.warning(f"Could not fetch themes: {e}")
            
            # Get the members of each workspace
            for workspace in discovery['workspaces']:
                logger.info(f"Fetching members for workspace {workspace['id']}...")
                discovery['workspace_members'].extend(self.typeform.get_workspace_members(workspace['id']))
            logger.info(f"Found {len(discovery['workspace_members'])} workspace members")
            
            # Get all forms
            logger.info("Fetching forms...")
            forms_response = self.typeform.get_forms()
            all_forms = forms_response.get('items', [])
            
            # Get detailed info for each form
            for form_summary in all_forms:
                logger.info(f"Fetching details for form: {form_summary.get('title')}")
                
                try:
                    # Get full form details
                    form = self.typeform.get_form(form_summary['id'])
                    
                    # Get response count
                    responses = self.typeform.get_responses(form_summary['id'], page_size=1)
                    response_count = responses.get('total_items', 0)
                    
                    form['response_count'] = response_count
                    discovery['total_responses'] += response_count
                    self.stats['responses_found'] += response_count
                    discovery['forms'].append(form)
                    
                    logger.info(f"  - {len(form.get('fields', []))} fields, {response_count} responses")
                    
                except Exception as e:
                    logger.error(f"Failed to get details for form {form_summary['id']}: {e}")
            
            # Calculate statistics
            discovery['statistics'] = {
                'workspaces': len(discovery['workspaces']),
                'forms': len(discovery['forms']),
                'total_responses': discovery['total_responses'],
                'users': len(discovery['workspace_members']),
                'themes': len(discovery['themes']),
                'total_fields': sum(len(f.get('fields', [])) for f in discovery['forms']),
                'avg_fields_per_form': sum(len(f.get('fields', [])) for f in discovery['forms']) / max(len(discovery['forms']), 1)
            }
            
            logger.info(f"\nDiscovery Summary:")
            for key, value in discovery['statistics'].items():
                logger.info(f"  - {key}: {value}")
            
            # Save checkpoint
            self.checkpoint.save_checkpoint('discovery', 'mapping', 'all', data=discovery)
            
        except Exception as e:
            logger.error(f"Discovery failed: {e}")
            raise
        
        return discovery
    
    def phase2_users(self, discovery_data: Dict[str, Any]) -> Dict[str, str]:
        """Phase 2: Migrate users"""
        logger.info("\n" + "="*50)
        logger.info("PHASE 2: USER MIGRATION")
        logger.info("="*50)
        
        # Check for checkpoint
        checkpoint_data = self.checkpoint.get_checkpoint('users', 'mapping', 'all')
        if checkpoint_data and checkpoint_data.get('data'):
            logger.info("Resuming from users checkpoint")
            return checkpoint_data['data']
        
        user_mapping = {}
        
        # Transform workspace
        if discovery_data['workspaces']:
            workspace = discovery_data['workspaces'][0]
            logger.info(f"Transforming workspace: {workspace.get('name')}")
            org_config = self.user_transformer.transform_workspace(workspace)
            logger.info(f"Organization config: {org_config['name']}")
        
        # Transform members
        members = one_per_person(discovery_data.get('workspace_members', []), 'user_id', 'role')
        logger.info(f"Transforming {len(members)} workspace members...")
        
        for member in members:
            try:
                user = self.user_transformer.transform(member)
                member_id = self.missing_members.member_id(
                    email=user['email'],
                    first_name=user['first_name'],
                    last_name=user['last_name'],
                    role=user['role'],
                    active=user['status'] == 'active'
                )
                if member_id:
                    user_mapping[user['email']] = member_id
                
            except Exception as e:
                logger.error(f"Failed to migrate user {member.get('email')}: {e}")
                self.stats['errors'].append(f"User migration: {e}")
                continue
        
        self.stats['users_migrated'] = len(user_mapping)
        logger.info(f"\nUser migration complete: {len(user_mapping)} users mapped")
        
        # Save checkpoint
        self.checkpoint.save_checkpoint('users', 'mapping', 'all', data=user_mapping)
        
        return user_mapping
    
    def phase3_templates(self, discovery_data: Dict[str, Any]) -> Dict[str, str]:
        """Phase 3: Migrate forms as templates"""
        logger.info("\n" + "="*50)
        logger.info("PHASE 3: TEMPLATE (FORM) MIGRATION")
        logger.info("="*50)
        
        # Check for checkpoint
        checkpoint_data = self.checkpoint.get_checkpoint('templates', 'mapping', 'all')
        if checkpoint_data and checkpoint_data.get('data'):
            logger.info("Resuming from templates checkpoint")
            return checkpoint_data['data']
        
        template_mapping = {}
        forms = discovery_data.get('forms', [])
        
        logger.info(f"Migrating {len(forms)} forms as blueprints...\n")
        
        for form in forms:
            try:
                form_id = form.get('id')
                form_title = form.get('title', 'Untitled')
                field_count = len(form.get('fields', []))
                
                logger.info(f"Processing form: {form_title}")
                logger.info(f"  - ID: {form_id}")
                logger.info(f"  - Fields: {field_count}")
                logger.info(f"  - Responses: {form.get('response_count', 0)}")
                
                # Transform to blueprint
                blueprint = self.template_transformer.transform(form)
                logger.info(f"  - Complexity: {blueprint['metadata'].get('complexity', 'unknown')}")
                logger.info(f"  - Steps: {len(blueprint.get('steps', []))}")
                
                if not self.dry_run:
                    # Create blueprint in Tallyfy
                    # Pass the fields by name. Handing the whole dict to a
                    # positional `name` parameter made the client slice a dict
                    # (`name[:250]`), so template creation could never succeed.
                    # The field transformer returns None for group/statement/
                    # screen items, and normalize_captures raises on a non-dict,
                    # so drop those before building the prerun array.
                    kickoff_fields = [
                        field
                        for field in (blueprint.get('kickoff_form') or {}).get('fields', [])
                        if field
                    ]
                    self.left_out += left_out(blueprint, blueprint['steps'], kickoff_fields)
                    result = self.tallyfy.create_checklist(
                        name=blueprint['name'],
                        description=blueprint.get('description', ''),
                        steps=blueprint.get('steps'),
                        prerun=kickoff_fields or None,
                    )
                    
                    if result:
                        template_mapping[form_id] = result['id']
                        logger.info(f"  ✓ Created blueprint: {result['id']}")
                else:
                    # Dry run - generate fake ID
                    template_mapping[form_id] = f"dry_run_template_{len(template_mapping)}"
                    logger.info(f"  [DRY RUN] Would create blueprint")
                
                self.stats['forms_migrated'] += 1
                
            except Exception as e:
                logger.error(f"Failed to migrate form {form.get('title')}: {e}")
                self.stats['errors'].append(f"Form migration: {e}")
            
            # Add delay to avoid rate limits
            time.sleep(1)
        
        logger.info(f"\nTemplate migration complete: {len(template_mapping)} forms migrated")
        
        # Save checkpoint
        self.checkpoint.save_checkpoint('templates', 'mapping', 'all', data=template_mapping)
        
        return template_mapping
    
    def create_guests(self, discovery_data: Dict[str, Any], template_mapping: Dict[str, str]):
        """Somebody who only filled in a form becomes a guest, if that form is a template now"""
        logger.info("\nExtracting respondent users from form responses...")
        forms = [form for form in discovery_data.get('forms', []) if form.get('id') in template_mapping]
        all_responses = []
        for form in forms[:5]:  # Sample first 5 forms
            try:
                responses = self.typeform.get_responses(form['id'], page_size=self.config.get('max_responses_per_form', 50))
                all_responses.extend(responses.get('items', []))
            except Exception as e:
                logger.warning(f"Could not extract respondents from form {form['id']}: {e}")
        
        respondent_users = self.user_transformer.extract_respondent_users(all_responses)
        logger.info(f"Found {len(respondent_users)} unique respondents")
        
        for user in respondent_users:
            if self.dry_run or self.missing_members.knows(user['email']):
                continue
            try:
                self.tallyfy.create_guest(user['email'], f"{user['first_name']} {user['last_name']}".strip())
                logger.info(f"  ✓ Created guest: {user['email']}")
            except Exception as e:
                logger.warning(f"Could not create guest user {user['email']}: {e}")
    
    def phase4_instances(self, discovery_data: Dict[str, Any], 
                        template_mapping: Dict[str, str]) -> Dict[str, str]:
        """Phase 4: Migrate form responses as instances"""
        logger.info("\n" + "="*50)
        logger.info("PHASE 4: INSTANCE (RESPONSE) MIGRATION")
        logger.info("="*50)
        
        # Check for checkpoint
        checkpoint_data = self.checkpoint.get_checkpoint('instances', 'mapping', 'all')
        if checkpoint_data and checkpoint_data.get('data'):
            logger.info("Resuming from instances checkpoint")
            return checkpoint_data['data']
        
        instance_mapping = {}
        forms = discovery_data.get('forms', [])
        
        # Limit responses per form for performance
        max_responses_per_form = self.config.get('max_responses_per_form', 50)
        
        logger.info(f"Migrating responses (max {max_responses_per_form} per form)...\n")
        
        for form in forms:
            form_id = form.get('id')
            form_title = form.get('title', 'Untitled')
            
            # Skip if no blueprint mapping
            if form_id not in template_mapping:
                logger.warning(f"Skipping responses for unmapped form: {form_title}")
                continue
            
            blueprint_id = template_mapping[form_id]
            
            try:
                # Get responses
                logger.info(f"Fetching responses for: {form_title}")
                responses = self.typeform.get_responses(form_id, page_size=max_responses_per_form)
                response_items = responses.get('items', [])
                
                if not response_items:
                    logger.info(f"  - No responses to migrate")
                    continue
                
                logger.info(f"  - Found {len(response_items)} responses")

                left = form.get('response_count', 0) - len(response_items)
                if left > 0:
                    self.stats['errors'].append(
                        f"{form_title}: {left} more responses are not migrated. A run takes {len(response_items)} of a form (MAX_RESPONSES_PER_FORM).")
                
                if self.dry_run:
                    logger.info(f"    [DRY RUN] Would create {len(response_items)} processes")
                    self.stats['responses_migrated'] += len(response_items)
                    continue
                
                # Kick-off field definitions for the target template. Without
                # them every prerun value is discarded by the API, so a failure
                # here must skip the form rather than launch empty processes.
                try:
                    kickoff_fields = self.kickoff_fields.require(blueprint_id)
                except KickoffFieldError as e:
                    logger.error(f"  - Cannot migrate responses for {form_title}: {e}")
                    self.stats['errors'].append(f"{form_title}: {e}")
                    continue

                # Each answer names its question only by its id, also inside a group or a matrix
                questions = {'fields': self.template_transformer.with_grouped_questions(form.get('fields', []))}

                # Create a process for each response
                for idx, response in enumerate(response_items):
                    response_id = response.get('response_id', f"response_{idx}")
                    try:
                        process = self.instance_transformer.transform(response, blueprint_id, questions, kickoff_fields)
                        for answer in process['unplaced']:
                            self.stats['errors'].append(f"Response {response_id}: Tallyfy has no place for this answer. {answer}")
                        created = self.tallyfy.create_run(
                            checklist_id=process['checklist_id'],
                            name=process['name'],
                            prerun_data=process['prerun']
                        )
                        instance_mapping[response_id] = created['id']
                        self.stats['responses_migrated'] += 1
                        logger.info(f"    ✓ Created process for response {response_id[:8]}")
                    except Exception as e:
                        logger.error(f"    ✗ Failed to migrate response {response_id[:8]}: {e}")
                        self.stats['errors'].append(f"Response {response_id}: {refusal_reason(e)}")
                    
                    # Add delay to avoid rate limits
                    if idx % 10 == 0:
                        time.sleep(1)
                
            except Exception as e:
                logger.error(f"Failed to migrate responses for {form_title}: {e}")
                self.stats['errors'].append(f"{form_title}: {e}")
        
        logger.info(f"\nInstance migration complete: {len(instance_mapping)} responses migrated")
        
        # Save checkpoint
        self.checkpoint.save_checkpoint('instances', 'mapping', 'all', data=instance_mapping)
        
        return instance_mapping
    
    def phase5_validation(self, user_mapping: Dict[str, str],
                         template_mapping: Dict[str, str],
                         instance_mapping: Dict[str, str]) -> Dict[str, Any]:
        """Phase 5: Validate migration"""
        logger.info("\n" + "="*50)
        logger.info("PHASE 5: VALIDATION")
        logger.info("="*50)
        
        validation_results = {
            'timestamp': datetime.now().isoformat(),
            'users': {'expected': len(user_mapping), 'validated': 0},
            'templates': {'expected': len(template_mapping), 'validated': 0},
            'instances': {'expected': len(instance_mapping), 'validated': 0},
            'issues': []
        }
        
        if self.dry_run:
            logger.info("[DRY RUN] Skipping validation")
            return validation_results
        
        # Validate users
        logger.info("Validating users...")
        for email, tallyfy_id in list(user_mapping.items())[:10]:  # Sample validation
            if self.validator.validate_user(tallyfy_id):
                validation_results['users']['validated'] += 1
            else:
                validation_results['issues'].append(f"User validation failed: {email}")
        
        # Validate templates
        logger.info("Validating templates...")
        for form_id, blueprint_id in template_mapping.items():
            if self.validator.validate_template(blueprint_id):
                validation_results['templates']['validated'] += 1
            else:
                validation_results['issues'].append(f"Template validation failed: {form_id}")
        
        # Validate instances
        logger.info("Validating instances...")
        for response_id, process_id in list(instance_mapping.items())[:10]:  # Sample
            if self.validator.validate_instance(process_id):
                validation_results['instances']['validated'] += 1
            else:
                validation_results['issues'].append(f"Instance validation failed: {response_id}")
        
        # Summary
        logger.info(f"\nValidation Summary:")
        logger.info(f"  - Users: {validation_results['users']['validated']}/{validation_results['users']['expected']}")
        logger.info(f"  - Templates: {validation_results['templates']['validated']}/{validation_results['templates']['expected']}")
        logger.info(f"  - Instances: {validation_results['instances']['validated']}/{validation_results['instances']['expected']}")
        
        if validation_results['issues']:
            logger.warning(f"  - Issues found: {len(validation_results['issues'])}")
            for issue in validation_results['issues'][:5]:
                logger.warning(f"    • {issue}")
        
        return validation_results
    
    def generate_report(self, validation_results: Dict[str, Any]) -> Dict[str, Any]:
        """Generate final migration report"""
        self.stats['end_time'] = datetime.now()
        duration = (self.stats['end_time'] - self.stats['start_time']).total_seconds()
        
        report = {
            'migration_id': self.migration_id,
            'status': 'completed' if not self.stats['errors'] else 'completed_with_errors',
            'mode': 'dry_run' if self.dry_run else 'live',
            'duration_seconds': duration,
            'statistics': {
                'forms_migrated': self.stats['forms_migrated'],
                'responses_migrated': self.stats['responses_migrated'],
                'responses_not_migrated': max(0, self.stats['responses_found'] - self.stats['responses_migrated']),
                'users_migrated': self.stats['users_migrated']
            },
            **self.missing_members.report(),
            'incomplete_templates': self.tallyfy.incomplete_templates,
            'left_out': self.left_out,
            'validation': validation_results,
            'errors': self.stats['errors'],
            'ai_enhanced': bool(self.ai_client)
        }
        
        # Save report
        report_file = f"typeform_migration_report_{self.migration_id}.json"
        with open(report_file, 'w') as f:
            json.dump(report, f, indent=2)
        
        logger.info(f"\nReport saved to: {report_file}")
        
        return report


def main():
    """Main entry point"""
    parser = argparse.ArgumentParser(description='Typeform to Tallyfy migration')
    parser.add_argument('--dry-run', action='store_true', help='Preview without changing anything in Tallyfy')
    add_invite_switch(parser)
    args = parser.parse_args()
    
    # Load configuration from environment
    config = {
        'typeform_api_key': os.getenv('TYPEFORM_API_KEY'),
        'tallyfy_api_key': os.getenv('TALLYFY_API_KEY'),
        'tallyfy_org_id': os.getenv('TALLYFY_ORG_ID'),
        'anthropic_api_key': os.getenv('ANTHROPIC_API_KEY'),
        'dry_run': args.dry_run or dry_run_is_set(),
        'invite_missing_members': args.invite_missing_members,
        'max_responses_per_form': int(os.getenv('MAX_RESPONSES_PER_FORM', '50'))
    }
    
    # Validate required configuration
    if not config['typeform_api_key']:
        logger.error("TYPEFORM_API_KEY environment variable is required")
        sys.exit(1)
    
    if not config['tallyfy_api_key']:
        logger.error("TALLYFY_API_KEY environment variable is required")
        sys.exit(1)
    
    if not config['tallyfy_org_id']:
        logger.error("TALLYFY_ORG_ID environment variable is required")
        sys.exit(1)
    
    # Create and run migrator
    migrator = TypeformMigrator(config)
    
    try:
        report = migrator.migrate()
        
        # Print summary
        print("\n" + "="*50)
        print("MIGRATION SUMMARY")
        print("="*50)
        print(f"Status: {report['status']}")
        print(f"Duration: {report['duration_seconds']:.2f} seconds")
        print(f"Forms Migrated: {report['statistics']['forms_migrated']}")
        print(f"Responses Migrated: {report['statistics']['responses_migrated']}")
        print(f"Users Migrated: {report['statistics']['users_migrated']}")
        print(f"Missing Members: {len(report['missing_members'])}")
        print(f"Errors: {len(report['errors'])}")
        print(f"Responses Not Migrated: {report['statistics']['responses_not_migrated']}")
        
        sys.exit(0 if report['status'] == 'completed' else 1)
        
    except Exception as e:
        logger.error(f"Migration failed: {e}")
        sys.exit(1)


if __name__ == '__main__':
    main()