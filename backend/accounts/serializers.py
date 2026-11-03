from django.contrib.auth import get_user_model
from rest_framework import serializers

User = get_user_model()


class UserSerializer(serializers.ModelSerializer):
    roles = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ['id', 'cc_user_id', 'email', 'full_name', 'role', 'roles', 'status', 'is_active', 'created_at', 'updated_at']
        read_only_fields = fields

    def get_roles(self, user):
        return [user.role]
