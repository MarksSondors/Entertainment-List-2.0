from django.urls import path

from . import views

urlpatterns = [
    path('<int:year>/', views.recap_page, name='recap_page'),
    path('<int:year>/f/<slug:version>/<str:name>', views.recap_file, name='recap_file'),
    path('<int:year>/card/<str:username>/', views.recap_card, name='recap_card'),
    path('<int:year>/event/', views.recap_event, name='recap_event'),
    path('<int:year>/watchlist/', views.recap_watchlist, name='recap_watchlist'),
]
