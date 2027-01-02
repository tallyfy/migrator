"""
Template Transformer
Transforms Process Street workflows/checklists to Tallyfy checklists
"""

import logging
import json
from typing import Dict, Any, List, Optional
from .base_transformer import BaseTransformer

logger = logging.getLogger(__name__)


class TemplateTransformer(BaseTransformer):
    """Transform Process Street workflows to Tallyfy checklists"""
    
    def transform(self, ps_workflow: Dict[str, Any]) -> Dict[str, Any]:
        """
        Transform Process Street workflow to Tallyfy checklist
        
        Args:
            ps_workflow: Process Street workflow object
            
        Returns:
            Tallyfy checklist object with steps
        """
        ps_id = ps_workflow.get('id', '')
        title = ps_workflow.get('name', ps_workflow.get('title', 'Untitled'))
        
        # Check if already mapped
        tallyfy_id = self.get_mapped_id(ps_id, 'multiselect')
        if not tallyfy_id:
            tallyfy_id = self.generate_tallyfy_id('chk', ps_id)
        
        # Build Tallyfy checklist object
        tallyfy_checklist = {
            'id': tallyfy_id,
            'title': title,
            'description': self.clean_html(ps_workflow.get('description', '')),
            'status': 'active' if ps_workflow.get('active', True) else 'inactive',
            'is_template': True,
            'is_public': ps_workflow.get('public', False),
            'version': ps_workflow.get('version', 1),
            'category': self._map_category(ps_workflow.get('folder', '')),
            'tags': ps_workflow.get('tags', []),
            'icon': ps_workflow.get('icon', 'clipboard'),
            'color': ps_workflow.get('color', '#4A90E2'),
            'created_at': self.convert_datetime(ps_workflow.get('created_at')),
            'updated_at': self.convert_datetime(ps_workflow.get('updated_at')),
            'created_by': self.get_mapped_id(ps_workflow.get('owner_id'), 'user'),
            
            # Configuration
            'config': {
                'allow_comments': ps_workflow.get('allowComments', True),
                'allow_attachments': ps_workflow.get('allowAttachments', True),
                'require_approval': ps_workflow.get('requireApproval', False),
                'auto_assign': ps_workflow.get('autoAssign', False),
                'sequential': ps_workflow.get('sequential', True),
                'notify_on_complete': ps_workflow.get('notifyOnComplete', True),
                'archive_on_complete': ps_workflow.get('archiveOnComplete', False),
                'recurring': ps_workflow.get('recurring', False),
                'recurring_config': self._transform_recurring_config(ps_workflow.get('recurringConfig', {}))
            },
            
            # Steps will be added separately
            'steps': [],
            
            # Form fields at template level
            'field': []
        }
        
        # Add external reference
        tallyfy_checklist = self.add_external_reference(tallyfy_checklist, ps_id, 'workflow')
        
        # Transform tasks to steps
        if 'tasks' in ps_workflow:
            tallyfy_checklist['steps'] = self._transform_tasks(ps_workflow['tasks'])
        
        # Transform form fields to field
        if 'formFields' in ps_workflow:
            tallyfy_checklist['field'] = self._transform_form_fields(ps_workflow['formFields'])
        
        # Tallyfy doesn't get these, so the report names them in the words of Process Street
        tallyfy_checklist['webhooks'] = ps_workflow.get('webhooks')
        tallyfy_checklist['rules'] = ps_workflow.get('conditionalLogic')
        tallyfy_checklist['permissions'] = ps_workflow.get('permissions')
        
        # Store ID mapping
        self.map_id(ps_id, tallyfy_id, 'multiselect')
        
        logger.debug(f"Transformed workflow: {title} ({ps_id} -> {tallyfy_id})")
        
        return tallyfy_checklist
    
    def _map_category(self, folder: str) -> str:
        """
        Map Process Street folder to Tallyfy category
        
        Args:
            folder: Process Street folder name
            
        Returns:
            Tallyfy category name
        """
        if not folder:
            return 'General'
        
        # Clean up folder name
        category = folder.strip().replace('/', ' - ')
        
        return category
    
    def _transform_recurring_config(self, ps_config: Dict[str, Any]) -> Dict[str, Any]:
        """
        Transform recurring configuration
        
        Args:
            ps_config: Process Street recurring config
            
        Returns:
            Tallyfy recurring configuration
        """
        if not ps_config:
            return {}
        
        return {
            'frequency': ps_config.get('frequency', 'daily'),
            'interval': ps_config.get('interval', 1),
            'days_of_week': ps_config.get('daysOfWeek', []),
            'day_of_month': ps_config.get('dayOfMonth'),
            'time': ps_config.get('time', '09:00'),
            'timezone': ps_config.get('timezone', 'UTC'),
            'end_date': self.convert_datetime(ps_config.get('endDate'))
        }
    
    def _transform_tasks(self, ps_tasks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """
        Transform Process Street tasks to Tallyfy steps
        
        Args:
            ps_tasks: List of Process Street tasks
            
        Returns:
            List of Tallyfy steps
        """
        tallyfy_steps = []
        
        for i, task in enumerate(ps_tasks):
            ps_task_id = task.get('id', '')
            
            # Generate step ID
            tallyfy_step_id = self.generate_tallyfy_id('stp', ps_task_id)
            
            # Determine task type
            task_type = self._determine_task_type(task)
            
            tallyfy_step = {
                'id': tallyfy_step_id,
                'title': task.get('title', task.get('name', f'Step {i+1}')),
                'description': self.clean_html(task.get('description', '')),
                'task_type': task_type,
                'position': task.get('position', i),
                'is_required': task.get('required', True),
                'is_blocking': task.get('stopTask', False),
                
                # Assignment
                'assignment_type': self._map_assignment_type(task.get('assigneeType', 'any')),
                'assigned_to': task.get('assignee'),
                'role_assignment': task.get('roleAssignment'),
                
                # Timing
                'estimated_duration': task.get('estimatedDuration', 0),
                'deadline_config': self._transform_deadline_config(task.get('dueDateConfig')),
                
                # Dependencies
                'dependencies': task.get('dependencies'),
                
                # Visibility rules
                'visibility_rules': task.get('conditionalShow'),
                
                # Task-specific configuration
                'config': self._get_task_config(task, task_type)
            }
            
            # Add external reference
            tallyfy_step['external_ref'] = ps_task_id
            
            # Handle form fields within task
            if 'formFields' in task:
                tallyfy_step['field'] = self._transform_form_fields(task['formFields'])
            
            # Store ID mapping
            self.map_id(ps_task_id, tallyfy_step_id, 'step')
            
            tallyfy_steps.append(tallyfy_step)
        
        return tallyfy_steps
    
    def _determine_task_type(self, task: Dict[str, Any]) -> str:
        """
        Determine Tallyfy task type from Process Street task
        
        Args:
            task: Process Street task object
            
        Returns:
            Tallyfy task type
        """
        if task.get('approvalRequired') or task.get('type') == 'approval':
            return 'approval'
        elif task.get('formFields') or task.get('type') == 'form':
            return 'form'
        elif task.get('type') == 'decision':
            return 'decision'
        elif task.get('type') == "text":
            return "text"
        else:
            return 'normal'
    
    def _map_assignment_type(self, ps_type: str) -> str:
        """
        Map Process Street assignment type to Tallyfy
        
        Args:
            ps_type: Process Street assignment type
            
        Returns:
            Tallyfy assignment type
        """
        mapping = {
            'specific': 'specific',
            'role': 'role',
            'any': 'any',
            'dynamic': 'dynamic',
            'group': 'group',
            'self': 'self'
        }
        
        return mapping.get(ps_type, 'any')
    
    def _transform_deadline_config(self, ps_config: Optional[Dict]) -> Dict[str, Any]:
        """
        Transform deadline/due date configuration
        
        Args:
            ps_config: Process Street due date config
            
        Returns:
            Tallyfy deadline configuration
        """
        if not ps_config:
            return {}
        
        return {
            'type': ps_config.get('type', 'none'),  # none, fixed, relative
            'fixed_date': self.convert_datetime(ps_config.get('fixedDate')),
            'relative_days': ps_config.get('relativeDays'),
            'relative_to': ps_config.get('relativeTo', 'process_start'),  # process_start, step_complete
            'business_days_only': ps_config.get('businessDaysOnly', False),
            'reminder_before': ps_config.get('reminderBefore')
        }
    
    def _get_task_config(self, task: Dict, task_type: str) -> Dict[str, Any]:
        """
        Get task-specific configuration based on type
        
        Args:
            task: Process Street task
            task_type: Determined task type
            
        Returns:
            Task configuration for Tallyfy
        """
        config = {
            'allow_comments': task.get('allowComments', True),
            'allow_attachments': task.get('allowAttachments', True),
            'require_evidence': task.get('requireEvidence', False),
            'show_in_summary': task.get('showInSummary', True)
        }
        
        if task_type == 'approval':
            config['approval'] = {
                'approvers': task.get('approvers'),
                'approval_type': task.get('approvalType', 'any'),  # any, all, specific
                'rejection_action': task.get('rejectionAction', 'block')  # block, continue
            }
        
        elif task_type == 'form':
            config['form'] = {
                'submit_button_text': task.get('submitButtonText', 'Submit'),
                'save_draft': task.get('saveDraft', True),
                'validation_on_submit': task.get('validationOnSubmit', True)
            }
        
        elif task_type == "text":
            config["text"] = {
                'checklist_id': task.get('emailTemplateId'),
                'recipients': task.get('emailRecipients', []),
                'subject': task.get('emailSubject', ''),
                'send_automatically': task.get('sendAutomatically', False)
            }
        
        return config
    
    def _transform_form_fields(self, ps_fields: List[Dict]) -> List[Dict[str, Any]]:
        """
        Transform Process Street form fields to Tallyfy field
        
        Args:
            ps_fields: List of Process Street form fields
            
        Returns:
            List of Tallyfy field fields
        """
        from .form_transformer import FormTransformer
        
        form_transformer = FormTransformer(self.id_mapper)
        tallyfy_captures = []
        
        for field in ps_fields:
            tallyfy_captures.append(form_transformer.transform(field))
        
        return tallyfy_captures
